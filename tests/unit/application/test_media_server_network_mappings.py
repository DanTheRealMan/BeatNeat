"""Server sides named by network address (smb://, nfs://) and the JRiver connection (0.8.63)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from beatneat.application.media_server_settings import (
    JRiverConnection,
    NetworkPathMapping,
    local_path_for_server,
    map_network_path,
    network_server_root,
)
from beatneat.config import UserSettings


@pytest.mark.parametrize(
    ("value", "parsed"),
    [
        ("smb://nas/Music/", "smb://nas/Music"),
        ("SMB://nas/Music", "smb://nas/Music"),
        ("nfs://192.0.2.8/share/music", "nfs://192.0.2.8/share/music"),
        ("smb://[fd00::8]/Music", "smb://[fd00::8]/Music"),
        ("smb://nas", "smb://nas"),
        ("smb://user:secret@nas/Music", None),
        ("smb://nas:445/Music", None),
        ("smb://nas/../Music", None),
        ("smb://nas/Music/./x", None),
        ("smb://nas/Mu%20sic", None),
        ("smb://nas/Music?x=1", None),
        ("http://nas/Music", None),
        ("smb://nas//Music", None),
        ("smb://nas/Music\\x", None),
    ],
)
def test_network_server_roots_are_strict(value: str, parsed: str | None) -> None:
    assert network_server_root(value) == parsed


def test_paths_map_to_network_addresses_and_back() -> None:
    mappings = (
        NetworkPathMapping(local_root=r"M:\Music", server_root="smb://nas/Music/"),
        NetworkPathMapping(local_root=r"M:\Music\Jazz", server_root="nfs://nas/jazz"),
    )
    assert map_network_path(r"M:\Music\Rock\Song.mp3", mappings) == "smb://nas/Music/Rock/Song.mp3"
    assert map_network_path(r"m:\music\jazz\Take.flac", mappings) == "nfs://nas/jazz/Take.flac"
    assert map_network_path(r"M:\Other\Song.mp3", mappings) is None
    assert local_path_for_server("smb://NAS/music/Rock/Song.mp3", mappings) == (
        r"M:\Music\Rock\Song.mp3"
    )
    assert local_path_for_server("nfs://nas/jazz/Take.flac", mappings) == r"M:\Music\Jazz\Take.flac"
    assert local_path_for_server("smb://nas/Elsewhere/x.mp3", mappings) is None
    assert local_path_for_server("smb://nas/Music/../x.mp3", mappings) is None


def test_a_folder_whose_name_grows_when_it_is_folded_keeps_every_name_whole() -> None:
    mappings = (NetworkPathMapping(local_root=r"M:\Straße", server_root="smb://nas/Straße"),)
    for line in ("smb://nas/Straße/Jazz/x.mp3", "SMB://NAS/STRAßE/Jazz/x.mp3"):
        assert local_path_for_server(line, mappings) == r"M:\Straße\Jazz\x.mp3"
    # Another folder, also for Windows.
    assert local_path_for_server("smb://nas/Strasse/Jazz/x.mp3", mappings) is None


def test_drive_unc_and_posix_server_sides_still_map() -> None:
    windows = (NetworkPathMapping(local_root=r"M:\Music", server_root=r"\\NAS\Music"),)
    assert map_network_path(r"M:\Music\A\b.mp3", windows) == r"\\NAS\Music\A\b.mp3"
    assert local_path_for_server(r"\\nas\music\A\b.mp3", windows) == r"M:\Music\A\b.mp3"
    posix = (NetworkPathMapping(local_root="/srv/music", server_root="/Volumes/Music"),)
    assert map_network_path("/srv/music/A/b.mp3", posix) == "/Volumes/Music/A/b.mp3"
    # POSIX paths are case-sensitive.
    assert local_path_for_server("/volumes/music/A/b.mp3", posix) is None


def test_a_jriver_connection_takes_paths_but_never_network_addresses() -> None:
    connection = JRiverConnection.model_validate(
        {
            "enabled": True,
            "url": "http://127.0.0.1:52199",
            "mappings": [{"local_root": r"M:\Music", "server_root": r"\\NAS\Music"}],
        }
    )
    # A UNC share keeps the separator of its anchor, as for the other servers.
    assert connection.mappings[0].server_root == "\\\\NAS\\Music\\"
    with pytest.raises(ValidationError, match="never by an smb"):
        JRiverConnection.model_validate(
            {"mappings": [{"local_root": r"M:\Music", "server_root": "smb://nas/Music"}]}
        )
    with pytest.raises(ValidationError):
        JRiverConnection.model_validate({"username": "bad\nname"})
    with pytest.raises(ValidationError, match="private network"):
        JRiverConnection.model_validate({"url": "http://8.8.8.8:52199"})


def test_the_settings_defaults_follow_the_owner_s_answers() -> None:
    settings = UserSettings()
    assert settings.media_server_jriver.enabled is False and not settings.media_server_jriver.url
    assert settings.jriver_update_mode == "on_request"  # C6: until the real-install check
    assert settings.jriver_moved_files == "point"
    assert settings.media_server_history_copy == "daily"  # C2: daily at 03:00
    assert settings.media_server_request_pace == 20
    assert settings.media_server_trusted_certificates == []
    with pytest.raises(ValidationError):
        UserSettings.model_validate({"media_server_request_pace": 500})
