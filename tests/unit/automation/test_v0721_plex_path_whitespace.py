"""v0.7.21: Plex file paths keep repeated and trailing whitespace exactly.

Example: Plex stored
``.../Assorted/Weird Al Yankovic -  White And Nerdy.mp3`` (two spaces), but the Plex client read
every part file through the metadata text cleaner, which collapsed the two spaces into one. The
collapsed path is no file, so 11 written files ("Garth Brooks -  The River.mp3",
"Poptopia!  Power Pop Classics/...", "Butler, Jerry &  Brenda Lee Eager - ...") were reported
``not_in_plex`` although Plex had them.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Any
from urllib.parse import parse_qs, urlparse

from tests.unit.automation.test_v0721_plex_artist_identity import _Library

from beatneat.application.plex_integration import (
    PlexClient,
    PlexPathMapper,
    PlexTrack,
    _parse_track,
    _resolve_track_matches,
    plex_paths_equivalent,
)

QNAP = "/share/CACHEDEV1_DATA/Media/Music"
DOUBLE = f"{QNAP}/Main Library/My Music/Assorted/Weird Al Yankovic -  White And Nerdy.mp3"
SINGLE = f"{QNAP}/Main Library/My Music/Assorted/Weird Al Yankovic - White And Nerdy.mp3"
FOLDER = f"{QNAP}/Main Library/Poptopia!  Power Pop Classics/Big Star - September Gurls.mp3"
TRAILING = f"{QNAP}/Main Library/Garth Brooks/Garth Brooks - The River.mp3 "


def _item(rating_key: str, *files: str) -> dict[str, Any]:
    return {
        "ratingKey": rating_key,
        "title": "White And Nerdy",
        "grandparentTitle": "Weird Al Yankovic",
        "Media": [{"Part": [{"file": file} for file in files]}],
    }


class _PathIndex:
    """Plex's exact ``file=`` index; records every filter value it receives."""

    def __init__(self, files: Mapping[str, str]) -> None:
        self.files = dict(files)
        self.file_filters: list[str | None] = []

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        assert method == "GET", url
        parsed = urlparse(url)
        assert parsed.path == "/library/sections/1/all", url
        query = parse_qs(parsed.query)
        wanted = query.get("file", [None])[0]
        self.file_filters.append(wanted)
        title = query.get("title", [None])[0]
        metadata = [
            _item(key, file)
            for key, file in self.files.items()
            if (wanted is None or file == wanted) and (title is None or title == "White And Nerdy")
        ]
        start = int(headers.get("X-Plex-Container-Start", "0"))
        page = metadata[start:]
        return json.dumps(
            {
                "MediaContainer": {
                    "offset": start,
                    "size": len(page),
                    "totalSize": len(metadata),
                    "Metadata": page,
                }
            }
        ).encode()


def _track(rating_key: str, path: str) -> PlexTrack:
    return PlexTrack(
        rating_key=rating_key,
        file_path=path,
        title="White And Nerdy",
        artist=None,
        album=None,
        date=None,
        has_artwork=False,
    )


def test_part_files_and_library_locations_are_read_exactly() -> None:
    track = _parse_track(_item("20659", DOUBLE, TRAILING))

    assert track is not None
    assert track.file_path == DOUBLE
    assert track.file_paths == (DOUBLE, TRAILING)
    # Metadata text is still normalized.
    assert _parse_track(dict(_item("1", DOUBLE), title="  White   And Nerdy "))
    assert _parse_track(_item("2", "   ")) is None
    assert _parse_track(_item("3", "/music/a\x00b.mp3")) is None

    def sections(_m: str, _u: str, _h: Mapping[str, str], _t: float, _b: int) -> bytes:
        return json.dumps(
            {
                "MediaContainer": {
                    "Directory": [
                        {
                            "key": "1",
                            "title": "Music",
                            "type": "artist",
                            "Location": [{"path": f"{QNAP}/My  Music"}],
                        }
                    ]
                }
            }
        ).encode()

    (library,) = PlexClient("http://127.0.0.1:32400", transport=sections).list_music_libraries()
    assert library.locations == (f"{QNAP}/My  Music",)


def test_exact_whitespace_paths_match_only_themselves() -> None:
    for path in (DOUBLE, FOLDER, TRAILING):
        assert plex_paths_equivalent(path, path)
    assert not plex_paths_equivalent(DOUBLE, SINGLE)
    assert not plex_paths_equivalent(FOLDER, FOLDER.replace("!  ", "! "))
    assert not plex_paths_equivalent(TRAILING, TRAILING.rstrip())
    # The QNAP volume alias still applies to a double-spaced path.
    assert plex_paths_equivalent(DOUBLE, DOUBLE.replace("/CACHEDEV1_DATA", ""))

    resolved = _resolve_track_matches(
        [DOUBLE, SINGLE, FOLDER, TRAILING],
        [
            _track("20659", DOUBLE),
            _track("30000", SINGLE),
            _track("277514", FOLDER),
            _track("40000", TRAILING),
        ],
    )

    assert {path: track.rating_key for path, track in resolved.items()} == {
        DOUBLE: "20659",
        SINGLE: "30000",
        FOLDER: "277514",
        TRAILING: "40000",
    }
    assert {track.match_strategy for track in resolved.values()} == {"exact_path"}
    # The collapsed spelling of a double-spaced file is another file, never a match.
    assert _resolve_track_matches([SINGLE], [_track("20659", DOUBLE)]) == {}


def test_the_direct_path_query_sends_and_matches_the_exact_path() -> None:
    index = _PathIndex({"20659": DOUBLE, "277514": FOLDER, "40000": TRAILING})
    client = PlexClient("http://127.0.0.1:32400", transport=index)

    tracks = client.list_tracks_for_paths(
        "1",
        path_titles={DOUBLE: "White And Nerdy", FOLDER: "September Gurls", TRAILING: "The River"},
    )

    assert {track.matched_path: track.rating_key for track in tracks} == {
        DOUBLE: "20659",
        FOLDER: "277514",
        TRAILING: "40000",
    }
    assert {track.match_strategy for track in tracks} == {"exact_path"}
    assert sorted(value for value in index.file_filters if value) == sorted(
        [DOUBLE, FOLDER, TRAILING]
    )


def test_a_collapsed_plex_spelling_never_binds_the_double_spaced_file() -> None:
    client = PlexClient("http://127.0.0.1:32400", transport=_PathIndex({"30000": SINGLE}))

    assert client.list_tracks_for_paths("1", path_titles={DOUBLE: "White And Nerdy"}) == ()


def test_the_mapper_keeps_repeated_spaces_both_ways() -> None:
    mapper = PlexPathMapper("M:\\Music", QNAP)
    local = "M:\\Music\\Main Library\\My Music\\Assorted\\Weird Al Yankovic -  White And Nerdy.mp3"

    assert mapper.to_plex(local) == DOUBLE
    assert mapper.to_windows(DOUBLE) == PureWindowsPath(local)


def test_compare_and_the_path_identity_cache_keep_the_exact_path(
    tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    library = _Library(tmp_path, monkeypatch)
    try:
        library.artist(
            "a1", title="Weird Al Yankovic", guid="local://1", local_title="Weird Al Yankovic"
        )
        double = library.track(
            "20659",
            "Weird Al Yankovic -  White And Nerdy.mp3",
            album_artist="Weird Al Yankovic",
            parent="a1",
        )
        # A different Plex item whose path is the collapsed spelling.
        library.plex.add_track(
            "30000",
            "/music/Main Library/Weird Al Yankovic - White And Nerdy.mp3",
            artist="Someone Else",
            parent="a1",
            album="Other",
        )
        plex_path = "/music/Main Library/Weird Al Yankovic -  White And Nerdy.mp3"

        first = library.service.compare_plex([double], verify_artwork_content=False)

        (item,) = first["items"]
        assert (item["status"], item["rating_key"], item["plex_path"]) == (
            "synchronized",
            "20659",
            plex_path,
        )
        assert item["match_strategy"] == "exact_path"
        entry = library.service._plex_path_cache[plex_path.casefold()]
        assert (entry.mapped_path, entry.plex_item_path, entry.rating_key) == (
            plex_path,
            plex_path,
            "20659",
        )
        persisted = json.loads(
            library.service._plex_path_identity_cache_path.read_text(encoding="utf-8")
        )
        assert persisted["items"][plex_path.casefold()]["plex_item_path"] == plex_path

        second = library.service.compare_plex([double], verify_artwork_content=False)

        (item,) = second["items"]
        assert (item["status"], item["rating_key"]) == ("synchronized", "20659")
        assert item["match_strategy"] == "cached_rating_key"
    finally:
        library.service.close()
