"""v0.7.19: a folded Plex path match never binds one local file to another file's Plex item.

Example: Full Auto renamed "-Copy(1)" duplicates to "{artist} - {title}", and the new name
differed from an untouched original in the same folder only by typography (a U+2019 instead of
a plain apostrophe, a U+2010 hyphen, letter case). Plex path folding bound the copy to the
original's item, so every later sync overwrote the original's Plex metadata and reported
"synchronized".
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

import pytest

from beatneat.application.plex_integration import (
    PlexClient,
    PlexLocalFileProbe,
    PlexPathMapper,
    PlexTrack,
    _resolve_track_matches,
    plex_track_is_same_file,
)

ORIGINAL = "Spoon - Don't You Evah.mp3"
COPY = "Spoon - Don\u2019t You Evah.mp3"
ALT_ORIGINAL = "Alt-J - Breezeblocks.mp3"
ALT_COPY = "alt\u2010J - Breezeblocks.mp3"


def _library(tmp_path: Path, *names: str) -> Path:
    folder = tmp_path / "library" / "Unfiled"
    folder.mkdir(parents=True)
    for name in names:
        (folder / name).write_bytes(b"synthetic")
    return folder


def _to_local(tmp_path: Path):  # type: ignore[no-untyped-def]
    root = tmp_path / "library"

    def to_local(plex_path: str) -> PurePath | None:
        parts = PurePosixPath(plex_path).parts
        if parts[:2] != ("/", "music"):
            return None
        return root.joinpath(*parts[2:])

    return to_local


def _plex(name: str) -> str:
    return f"/music/Unfiled/{name}"


def _track(rating_key: str, name: str) -> PlexTrack:
    return PlexTrack(
        rating_key=rating_key,
        file_path=_plex(name),
        title="Don't You Evah",
        artist="Spoon",
        album="Kill the Moonlight",
        date="2002",
        has_artwork=True,
    )


@pytest.mark.parametrize(("original", "copy"), [(ORIGINAL, COPY), (ALT_ORIGINAL, ALT_COPY)])
def test_a_copy_never_takes_the_item_of_its_existing_original(
    tmp_path: Path, original: str, copy: str
) -> None:
    _library(tmp_path, original, copy)
    probe = PlexLocalFileProbe(_to_local(tmp_path))

    # Before Plex scanned the copy it only knows the original.
    before = _resolve_track_matches(
        [_plex(copy), _plex(original)],
        [_track("1", original)],
        distinct_file=probe.is_distinct_file,
    )
    assert set(before) == {_plex(original)}
    assert before[_plex(original)].rating_key == "1"
    assert before[_plex(original)].match_strategy == "exact_path"
    assert (
        _resolve_track_matches(
            [_plex(copy)], [_track("1", original)], distinct_file=probe.is_distinct_file
        )
        == {}
    )

    # After the scan each file gets its own item, whatever the request order.
    after = _resolve_track_matches(
        [_plex(copy), _plex(original)],
        [_track("1", original), _track("2", copy)],
        distinct_file=probe.is_distinct_file,
    )
    assert {path: track.rating_key for path, track in after.items()} == {
        _plex(copy): "2",
        _plex(original): "1",
    }
    assert {track.match_strategy for track in after.values()} == {"exact_path"}


def test_exact_spellings_are_bound_before_any_folded_match_even_without_a_probe() -> None:
    resolved = _resolve_track_matches(
        [_plex(COPY), _plex(ORIGINAL)],
        [_track("1", ORIGINAL)],
    )
    # The copy (first in the request) can no longer steal the original's item.
    assert {path: track.rating_key for path, track in resolved.items()} == {_plex(ORIGINAL): "1"}


def test_a_genuinely_renamed_file_still_matches_its_old_item_until_plex_rescans(
    tmp_path: Path,
) -> None:
    _library(tmp_path, COPY)  # renamed from ORIGINAL, which is gone
    probe = PlexLocalFileProbe(_to_local(tmp_path))

    resolved = _resolve_track_matches(
        [_plex(COPY)], [_track("1", ORIGINAL)], distinct_file=probe.is_distinct_file
    )

    assert resolved[_plex(COPY)].rating_key == "1"
    assert resolved[_plex(COPY)].match_strategy == "canonical_punctuation_path"
    assert plex_track_is_same_file(_plex(COPY), _track("1", ORIGINAL), probe.is_distinct_file)


def test_the_probe_fails_closed_and_recognizes_a_case_insensitive_alias(tmp_path: Path) -> None:
    listings: dict[str, list[str]] = {}

    def list_directory(directory: PurePath) -> list[str]:
        if str(directory) not in listings:
            raise OSError("share offline")
        return listings[str(directory)]

    to_local = _to_local(tmp_path)
    folder = str(tmp_path / "library" / "Unfiled")
    probe = PlexLocalFileProbe(to_local, list_directory=list_directory)
    # An unreadable directory cannot prove the item is the same file.
    assert probe.is_distinct_file(_plex(ALT_COPY), _plex(ALT_ORIGINAL)) is True

    listings[folder] = ["Alt-J - Breezeblocks.mp3"]
    probe = PlexLocalFileProbe(to_local, list_directory=list_directory)
    # Windows lists the one entry in Plex's spelling for a case-only difference.
    assert probe.is_distinct_file(_plex("alt-J - Breezeblocks.mp3"), _plex(ALT_ORIGINAL)) is False
    # The same file never needs a listing, and an unmapped path fails closed.
    assert probe.is_distinct_file(_plex(ALT_ORIGINAL), _plex(ALT_ORIGINAL)) is False
    assert probe.is_distinct_file(_plex(ALT_ORIGINAL), "/elsewhere/x.mp3") is True
    assert PlexLocalFileProbe(None).is_distinct_file(_plex(COPY), _plex(ORIGINAL)) is True


def test_path_mapper_maps_plex_paths_back_including_the_qnap_alias() -> None:
    mapper = PlexPathMapper("M:\\Music", "/share/CACHEDEV1_DATA/Media/Music")

    assert mapper.to_windows("/share/CACHEDEV1_DATA/Media/Music/Rock/A.mp3") == (
        PureWindowsPath("M:\\Music\\Rock\\A.mp3")
    )
    assert mapper.to_windows("/share/Media/Music/Rock/A.mp3") == (
        PureWindowsPath("M:\\Music\\Rock\\A.mp3")
    )
    assert mapper.to_windows("/share/Media/Videos/A.mp3") is None
    assert mapper.to_windows("/share/CACHEDEV1_DATA/Media/Music") is None
    assert mapper.to_windows("/share/CACHEDEV1_DATA/Media/Music/../x.mp3") is None


class _FoldingServer:
    """A fake Plex whose ``file=`` filter folds typography like production did."""

    def __init__(self, items: list[tuple[str, str]]) -> None:
        self.items = items

    @staticmethod
    def _fold(value: str) -> str:
        return value.replace("\u2019", "'").replace("\u2010", "-").casefold()

    def __call__(
        self, _method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(url).query)
        if "file" in query:
            items = [
                item for item in self.items if self._fold(item[1]) == self._fold(query["file"][0])
            ]
        elif "title" in query:
            items = list(self.items)
        else:
            items = list(self.items)
        start = int(headers.get("X-Plex-Container-Start", "0"))
        page = items[start:]
        return json.dumps(
            {
                "MediaContainer": {
                    "offset": start,
                    "size": len(page),
                    "totalSize": len(items),
                    "Metadata": [
                        {
                            "ratingKey": rating_key,
                            "title": "Don't You Evah",
                            "Media": [{"Part": [{"file": path}]}],
                        }
                        for rating_key, path in page
                    ],
                }
            }
        ).encode()


def test_client_lookup_leaves_the_copy_unresolved_through_every_fallback(tmp_path: Path) -> None:
    _library(tmp_path, ORIGINAL, COPY)
    probe = PlexLocalFileProbe(_to_local(tmp_path))
    client = PlexClient(
        "http://127.0.0.1:32400", transport=_FoldingServer([("1", _plex(ORIGINAL))])
    )

    matched = client.list_tracks_for_paths(
        "1",
        path_titles={_plex(COPY): "Don't You Evah"},
        distinct_file=probe.is_distinct_file,
    )

    assert matched == ()
