"""Plex physical-path authority must survive aliases and persisted identity hints."""

from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.application.plex_integration import PlexClient, PlexTrack, _resolve_track_matches
from beatneat.automation import service as automation_module
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

_EXPECTED = "/share/CACHEDEV1_DATA/Media/Music/LibraryA/Shared/Song.mp3"
_OTHER = "/share/CACHEDEV1_DATA/Media/Music/LibraryB/Shared/Song.mp3"
_CONFIG = (
    "http://plex.test:32400",
    "keyring:mp3-cleaner/plex",
    "1",
    "M:/Music",
    "/share/CACHEDEV1_DATA/Media/Music",
)


def _track(path: str, *, rating_key: str = "42") -> PlexTrack:
    return PlexTrack(rating_key, path, "Song", "Artist", "Album", "1982", True)


@pytest.mark.parametrize(
    "actual",
    [
        _OTHER,
        "/volume1/Media/Music/LibraryA/Shared/Song.mp3",
        _EXPECTED.replace("CACHEDEV1_DATA", "CACHEDEV3_DATA"),
        _EXPECTED.replace("Media", "Media2"),
        _EXPECTED.replace("LibraryA/", ""),
        _EXPECTED.replace("LibraryA/", "LibraryA/Extra/"),
    ],
)
def test_single_shared_suffix_never_binds_another_physical_copy(actual: str) -> None:
    assert _resolve_track_matches([_EXPECTED], [_track(actual)]) == {}


@pytest.mark.parametrize(
    "actual", [_EXPECTED, _EXPECTED.lower(), _EXPECTED.replace("/CACHEDEV1_DATA", "")]
)
def test_exact_and_supported_qnap_root_aliases_remain_usable(actual: str) -> None:
    found = _resolve_track_matches([_EXPECTED], [_track(actual)])
    assert found[_EXPECTED].rating_key == "42"
    assert found[_EXPECTED].matched_path == _EXPECTED


def test_temporarily_unindexed_rename_waits_until_its_exact_copy_appears() -> None:
    wrong, exact = _track(_OTHER), _track(_EXPECTED, rating_key="43")
    assert _resolve_track_matches([_EXPECTED], [wrong]) == {}
    found = _resolve_track_matches([_EXPECTED], [wrong, exact])
    assert found[_EXPECTED].rating_key == "43"
    assert found[_EXPECTED].match_strategy == "exact_path"


def test_supported_alias_with_two_rating_keys_remains_ambiguous() -> None:
    alias = _EXPECTED.replace("/CACHEDEV1_DATA", "")
    assert (
        _resolve_track_matches([_EXPECTED], [_track(alias), _track(alias, rating_key="43")]) == {}
    )


def test_multipart_track_is_matched_by_its_actual_member_not_first_copy() -> None:
    track = replace(_track(_OTHER), file_paths=(_OTHER, _EXPECTED))
    assert _resolve_track_matches([_EXPECTED], [track])[_EXPECTED].rating_key == "42"


def test_cache_insertion_cannot_preserve_a_forged_relative_alias(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "cache-insertion"))
    try:
        wrong = replace(
            _track(_OTHER), matched_path=_EXPECTED, match_strategy="unique_relative_path"
        )
        service._remember_plex_path_identities(configuration=_CONFIG, tracks=(wrong,))
        assert automation_module._plex_path_key(_EXPECTED) not in service._plex_path_cache
        assert automation_module._plex_path_key(_OTHER) in service._plex_path_cache
    finally:
        service.close()


def test_comparison_rejects_wrong_copy_even_with_matching_metadata_and_match_hint() -> None:
    wrong = replace(_track(_OTHER), matched_path=_EXPECTED, match_strategy="cached_rating_key")
    result = PlexClient("http://127.0.0.1:32400").compare(
        source_path="M:/Music/LibraryA/Shared/Song.mp3",
        plex_path=_EXPECTED,
        expected={"title": "Song", "artist": "Artist", "album": "Album"},
        track=wrong,
    )
    assert result.status == "not_in_plex"
    assert result.rating_key is None
    assert result.match_diagnostic and "path" in result.match_diagnostic.casefold()


@pytest.mark.parametrize(
    "actual, allowed",
    [
        (_OTHER, False),
        (_EXPECTED, True),
        (_EXPECTED.replace("/CACHEDEV1_DATA", ""), True),
        (_EXPECTED.replace("CACHEDEV1_DATA", "CACHEDEV3_DATA"), False),
    ],
)
def test_persisted_alias_requires_fresh_mapped_to_actual_authority_after_restart(
    tmp_path: Path, actual: str, allowed: bool
) -> None:
    paths = AppPaths.from_base(tmp_path / "legacy-cache")
    key = automation_module._plex_path_key(_EXPECTED)
    first = AutomationService.open(paths)
    try:
        # Synthesize the previous on-disk cache format, including an incorrect alias.
        first._plex_path_cache[key] = automation_module._PlexPathIdentityCacheEntry(
            expires_at=automation_module.time.time() + 3600,
            configuration_digest=automation_module._plex_cache_configuration_digest(_CONFIG),
            mapped_path=_EXPECTED,
            plex_item_path=actual,
            rating_key="42",
            parent_rating_key="7",
        )
        first._persist_plex_path_identity_cache()
    finally:
        first.close()

    class RatingClient:
        def list_tracks_by_rating_keys(
            self, *_args: object, **_kwargs: object
        ) -> tuple[PlexTrack, ...]:
            return (_track(actual),)

    second = AutomationService.open(paths)
    try:
        result = second._fresh_cached_plex_tracks(
            RatingClient(),  # type: ignore[arg-type]
            configuration=_CONFIG,
            mapped_paths=(_EXPECTED,),
            is_cancelled=None,
        )
        assert bool(result) is allowed
        assert (key in second._plex_path_cache) is allowed
    finally:
        second.close()
    third = AutomationService.open(paths)
    try:
        assert (key in third._plex_path_cache) is allowed
    finally:
        third.close()
