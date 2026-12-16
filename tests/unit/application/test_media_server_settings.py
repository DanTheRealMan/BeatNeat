"""Settings and path scopes for configured media servers."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from beatneat.application.media_server_settings import (
    MediaServerConnection,
    MediaServerPathMapping,
    NavidromeConnection,
    NavidromePathMapping,
    map_navidrome_path,
    map_server_path,
    server_paths_overlap,
)
from beatneat.config import UserSettings


def test_servers_default_off_and_round_trip_json_arrays() -> None:
    defaults = UserSettings()
    for connection in (
        defaults.media_server_jellyfin,
        defaults.media_server_emby,
        defaults.media_server_lidarr,
        defaults.media_server_navidrome,
    ):
        assert not connection.enabled
        assert connection.url == ""
        assert connection.mappings == ()

    configured = UserSettings.model_validate(
        {
            "media_server_jellyfin": {
                "enabled": True,
                "url": "https://MEDIA.example.invalid:443/proxy/",
                "mappings": [{"local_root": r"M:\Music", "server_root": "/audio/music"}],
            }
        }
    )
    normalized = configured.media_server_jellyfin
    assert normalized.url == "https://media.example.invalid/proxy"
    assert normalized.mappings == (
        MediaServerPathMapping(local_root=r"M:\Music", server_root="/audio/music"),
    )
    exported = configured.model_dump(mode="json")
    assert exported["media_server_jellyfin"]["mappings"] == [
        {"local_root": r"M:\Music", "server_root": "/audio/music"}
    ]
    assert UserSettings.model_validate(exported) == configured


def test_settings_validation_never_resolves_a_named_url(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("Settings validation performed a DNS lookup.")

    monkeypatch.setattr("socket.getaddrinfo", forbidden)
    assert MediaServerConnection(url="http://media.example.invalid:8096").url.endswith(":8096")


@pytest.mark.parametrize(
    "url",
    (
        "https://user:test-key@media.example.invalid",
        "https://media.example.invalid/proxy?key=test-key",
        "https://media.example.invalid/proxy/%2e%2e",
    ),
)
def test_settings_reject_unsafe_urls_without_echoing_the_input(url: str) -> None:
    with pytest.raises(ValidationError) as caught:
        MediaServerConnection(url=url)
    assert "test-key" not in str(caught.value)


def test_connection_fields_are_strict_and_nested_models_are_frozen() -> None:
    connection = UserSettings().media_server_emby
    with pytest.raises(ValidationError):
        connection.enabled = True
    with pytest.raises(ValidationError):
        MediaServerConnection.model_validate({"enabled": "yes"})
    with pytest.raises(ValidationError):
        MediaServerConnection.model_validate({"api_key": "test-key"})
    with pytest.raises(ValidationError):
        NavidromePathMapping.model_validate({"local_root": "/music", "library_id": True})


@pytest.mark.parametrize(
    "local_root",
    (
        "relative/music",
        r"M:Music",
        r"M:\Music\..\outside",
        "/music/../outside",
        r"\\server\..\music",
        r"\\?\GLOBALROOT\device",
        r"M:\Music.\Albums",
        "https://media.example.invalid/music",
    ),
)
def test_mapping_rejects_ambiguous_or_relative_roots(local_root: str) -> None:
    with pytest.raises(ValidationError):
        MediaServerPathMapping(local_root=local_root, server_root="/audio")


def test_media_mapping_uses_longest_component_match_and_preserves_suffix() -> None:
    mappings = (
        MediaServerPathMapping(local_root=r"M:\Music", server_root="/general"),
        MediaServerPathMapping(local_root=r"m:\Music\Jazz", server_root="/jazz"),
    )
    assert map_server_path(r"M:\MUSIC\JAZZ\Album\Song.mp3", mappings) == "/jazz/Album/Song.mp3"
    assert map_server_path(r"M:\Music\Jazzier\Song.mp3", mappings) == "/general/Jazzier/Song.mp3"
    assert map_server_path(r"M:\Music2\Song.mp3", mappings) is None
    assert map_server_path(r"M:\Music\Jazz\..\Song.mp3", mappings) is None


def test_mapping_supports_unc_and_validates_the_translated_suffix() -> None:
    to_windows = (
        MediaServerPathMapping(local_root="/source", server_root=r"\\server\share\Music"),
    )
    assert map_server_path("/source/Album/Song.mp3", to_windows) == (
        r"\\server\share\Music\Album\Song.mp3"
    )
    assert map_server_path("/Source/Album/Song.mp3", to_windows) is None
    assert map_server_path(r"/source/Album\Escape/Song.mp3", to_windows) is None
    assert map_server_path("/source/R:Escape/Song.mp3", to_windows) is None

    to_posix = (MediaServerPathMapping(local_root=r"\\SERVER\SHARE\MUSIC", server_root="/audio"),)
    assert (
        map_server_path("//server/share/music/Album/Song.mp3", to_posix) == "/audio/Album/Song.mp3"
    )
    assert map_server_path("//server/other/music/Album/Song.mp3", to_posix) is None


def test_duplicate_normalized_local_scope_is_rejected() -> None:
    mappings = (
        MediaServerPathMapping(local_root=r"M:\Music", server_root="/audio"),
        MediaServerPathMapping(local_root="m:/MUSIC/", server_root="/other"),
    )
    with pytest.raises(ValidationError):
        MediaServerConnection(mappings=mappings)
    assert map_server_path(r"M:\Music\Album\Song.mp3", mappings) is None


def test_navidrome_scans_the_changed_parent_under_the_most_specific_mapping() -> None:
    mappings = (
        NavidromePathMapping(local_root="/music", library_id=1),
        NavidromePathMapping(local_root="/music/Jazz", library_id=2, server_folder="Artists/Jazz"),
    )
    connection = NavidromeConnection(mappings=mappings)
    assert map_navidrome_path("/music/Root Song.mp3", connection.mappings) == (1, "")
    assert map_navidrome_path("/music/Other/Song.mp3", connection.mappings) == (1, "Other")
    assert map_navidrome_path("/music/Jazz/Album/Song.mp3", connection.mappings) == (
        2,
        "Artists/Jazz/Album",
    )
    assert map_navidrome_path("/music/Jazz", connection.mappings) is None
    assert map_navidrome_path("/music/Jazz/../Other/Song.mp3", connection.mappings) is None
    assert map_navidrome_path("/music-other/Jazz/Album/Song.mp3", connection.mappings) is None


def test_navidrome_mapping_uses_forward_slashes_and_preserves_folder_spelling() -> None:
    mappings = (
        NavidromePathMapping(local_root=r"M:\Music", library_id=3, server_folder="lossless"),
    )
    assert map_navidrome_path(r"m:\MUSIC\Café & Band\Live #1\Song.mp3", mappings) == (
        3,
        "lossless/Café & Band/Live #1",
    )


def test_navidrome_mapping_does_not_widen_an_unrepresentable_parent() -> None:
    mappings = (NavidromePathMapping(local_root="/music", library_id=1),)
    assert map_navidrome_path("/music/Other /Song.mp3", mappings) is None


@pytest.mark.parametrize("folder", ("/music", "../jazz", "jazz//live", "jazz ", r"Z:\music"))
def test_navidrome_requires_an_exact_library_relative_folder(folder: str) -> None:
    with pytest.raises(ValidationError):
        NavidromePathMapping(local_root="/music", library_id=1, server_folder=folder)


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    (
        ("/music", "/music/Albums", True),
        ("/music/Albums", "/music", True),
        ("/music", "/Music", False),
        ("/music", "/music-other", False),
        ("/music", "/music/../outside", False),
        (r"M:\Music", "m:/MUSIC/Albums", True),
        (r"M:\Music", r"M:\Music2", False),
        (r"M:\Music", "/Music", False),
        (r"\\server\share\Music", "//SERVER/SHARE/MUSIC/Album", True),
        (r"\\server\share", r"\\server\share2\Music", False),
    ),
)
def test_server_overlap_requires_exact_safe_component_boundaries(
    left: str, right: str, expected: bool
) -> None:
    assert server_paths_overlap(left, right) is expected


def test_a_named_kodi_device_reads_test_kodis_never_kodi_test_kodis() -> None:
    """0.8.64: the possessive of a Kodi device's name, from Settings or from a journaled label."""

    from beatneat.application.media_server_settings import KodiConnection, kodi_possessive

    assert KodiConnection(name="Test Kodi").possessive == "Test Kodi's"
    assert KodiConnection().possessive == "Kodi's"
    assert kodi_possessive("Kodi (Test Kodi)") == "Test Kodi's"
    assert kodi_possessive("Kodi") == "Kodi's"
