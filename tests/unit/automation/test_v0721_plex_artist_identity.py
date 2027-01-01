"""v0.7.21: a Plex agent match to a near-name artist is detected by exact folded identity.

Example: Plex's online agent matched the new local artist
"Alan O\u2019Day" (the files' album artist, curly apostrophe) to MusicBrainz "Dan O'Day"
(guid ``mbid://...``). plex.sync reported the track ``different`` (Album Artist "Alan O\u2019Day"
against "Dan O'Day") but neither unmatched the artist nor reported an artist mismatch: the
container check only looked at synchronized tracks and accepted only ``plex://`` guids as agent
matches. A different first name is a different artist; typographic spellings of one name are not.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from tests.retry_clock import clock_with_sleep

import beatneat.automation.service as automation_module
from beatneat.application.plex_integration import (
    PlexArtist,
    PlexClient,
    plex_artist_names_same_identity,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings

APOSTROPHE = "\u2019"
ALAN = f"Alan O{APOSTROPHE}Day"
MBID_GUID = "mbid://4b9d1d8c-0f37-4a1c-9a8e-2f7f3c1d5e11"
PLEX_GUID = "plex://artist/5d07bdaf403c64029085e1f3"


def _fold(value: str) -> str:
    return value.replace(APOSTROPHE, "'").casefold()


class _Mapper:
    def __init__(self, root: Path) -> None:
        self.root = root

    def to_plex(self, source: Path | str) -> str:
        return "/music/" + "/".join(Path(source).relative_to(self.root).parts)

    def to_windows(self, plex_path: str) -> PurePath | None:
        parts = PurePosixPath(plex_path).parts
        return self.root.joinpath(*parts[2:]) if parts[:2] == ("/", "music") else None


class _AgentPlex:
    """A Plex server whose tracks show their artist container's current (agent) title.

    A direct Album Artist edit keeps the track in the artist whose local (tag) identity has that
    name, as Plex did for "Alan O'Day": the edit cannot move it away from the agent's title.
    """

    def __init__(self) -> None:
        self.tracks: dict[str, dict[str, str]] = {}
        self.artists: dict[str, dict[str, str]] = {}
        self.unmatched: list[str] = []
        self.updates: list[dict[str, list[str]]] = []

    def add_track(self, key: str, path: str, *, artist: str, parent: str, album: str) -> None:
        self.tracks[key] = {
            "file": path,
            "title": Path(path).stem.split(" - ", 1)[-1],
            "artist": artist,
            "parent": parent,
            "album": album,
        }

    def _track(self, key: str) -> dict[str, Any]:
        track = self.tracks[key]
        return {
            "ratingKey": key,
            "type": "track",
            "librarySectionID": "1",
            "Field": track.get("locks", []),
            "title": track["title"],
            "originalTitle": track["artist"],
            "grandparentTitle": self.artists[track["parent"]]["title"],
            "grandparentRatingKey": track["parent"],
            "parentTitle": track["album"],
            "parentRatingKey": f"album-{track['parent']}-{track['album']}",
            "year": 1979,
            "Media": [{"Part": [{"file": track["file"]}]}],
        }

    def _update(self, query: dict[str, list[str]]) -> None:
        self.updates.append(query)
        track = self.tracks[query["id"][0]]
        track["locks"] = [
            {"name": name.removesuffix(".locked"), "locked": True}
            for name, values in query.items()
            if name.endswith(".locked") and values == ["1"]
        ]
        if "originalTitle.value" in query:
            track["artist"] = query["originalTitle.value"][0]
        if "album.title.value" in query:
            track["album"] = query["album.title.value"][0]
        wanted = query.get("artist.title.value", [None])[0]
        if wanted is not None:
            owner = next(
                (
                    key
                    for key, artist in self.artists.items()
                    if _fold(artist["local_title"]) == _fold(wanted)
                ),
                None,
            )
            if owner is not None:
                track["parent"] = owner

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        parts = parsed.path.strip("/").split("/")
        metadata: list[dict[str, Any]]
        if method == "PUT":
            if parsed.path == "/library/sections/1/all":
                self._update(query)
            elif parts[:2] == ["library", "metadata"] and parts[3] == "unmatch":
                artist = self.artists[parts[2]]
                artist["title"] = artist["local_title"]
                artist["guid"] = f"local://{parts[2]}"
                self.unmatched.append(parts[2])
            elif not (parts[:2] == ["library", "metadata"] and parts[3] == "refresh"):
                raise AssertionError(f"Unexpected Plex command: {method} {url}")
            return b""
        assert method == "GET", url
        if parsed.path == "/":
            return b'{"MediaContainer":{"machineIdentifier":"synthetic"}}'
        if parsed.path == "/library/sections/1/all":
            wanted = query.get("file", [None])[0]
            metadata = [
                self._track(key)
                for key, track in self.tracks.items()
                if wanted is None or track["file"] == wanted
            ]
        elif parts[:2] == ["library", "metadata"] and len(parts) == 4:
            if parts[3] == "allLeaves":
                metadata = [
                    self._track(key)
                    for key, track in self.tracks.items()
                    if track["parent"] == parts[2]
                ]
            else:
                assert parts[3] == "children", url
                metadata = [
                    self._track(key)
                    for key in self.tracks
                    if self._track(key)["parentRatingKey"] == parts[2]
                ]
        elif parts[:2] == ["library", "metadata"] and len(parts) == 3:
            metadata = []
            for key in parts[2].split(","):
                if key in self.tracks:
                    metadata.append(self._track(key))
                elif key in self.artists:
                    artist = self.artists[key]
                    metadata.append(
                        {
                            "ratingKey": key,
                            "type": "artist",
                            "title": artist["title"],
                            "guid": artist["guid"],
                        }
                    )
        else:
            raise AssertionError(f"Unexpected Plex request: {method} {url}")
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


class _Library:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path / "library"
        self.folder = self.root / "Main Library"
        self.folder.mkdir(parents=True)
        self.records: dict[str, SimpleNamespace] = {}
        self.plex = _AgentPlex()
        self.service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
        settings = UserSettings(
            plex_enabled=True,
            plex_credential_ref="keyring:synthetic",
            plex_library_key="1",
            plex_windows_root=str(self.root),
            plex_server_root="/music",
            plex_sync_mode="automatic",
        )
        client = PlexClient("http://127.0.0.1:32400", transport=self.plex)
        mapper = _Mapper(self.root)
        monkeypatch.setattr(
            self.service, "_configured_plex", lambda **_kwargs: (settings, client, mapper)
        )
        monkeypatch.setattr(self.service, "_settings", lambda: settings)
        # Verification polling waits between rounds; the fake settles immediately.
        monkeypatch.setattr(automation_module, "time", clock_with_sleep())

        def inventory(paths: list[Path], **_kwargs: object) -> list[SimpleNamespace]:
            records = []
            for path in paths:
                record = self.records.get(str(Path(path)).casefold())
                if record is None:
                    raise ValueError(f"Unknown inventory path: {path}")
                records.append(record)
            return records

        monkeypatch.setattr(self.service, "_inventory_records", inventory)
        # No research evidence: no provider-backed artist aliases for these synthetic files.
        monkeypatch.setattr(
            self.service, "_provider_backed_artist_aliases", lambda _path, **_kwargs: ()
        )

    def artist(self, key: str, *, title: str, guid: str, local_title: str) -> None:
        self.plex.artists[key] = {"title": title, "guid": guid, "local_title": local_title}

    def track(
        self,
        key: str,
        name: str,
        *,
        album_artist: str,
        parent: str,
        album: str = "The Pinnacle Collection",
        in_inventory: bool = True,
    ) -> Path:
        path = self.folder / name
        path.write_bytes(b"synthetic " + name.encode())
        if in_inventory:
            stat = path.stat()
            self.records[str(path).casefold()] = SimpleNamespace(
                path=path,
                title=path.stem.split(" - ", 1)[-1],
                artist=album_artist,
                album_artist=album_artist,
                album=album,
                date="1979",
                year=1979,
                artwork_count=0,
                status="ok",
                size_bytes=stat.st_size,
                modified_time_ns=stat.st_mtime_ns,
            )
        self.plex.add_track(
            key, "/music/Main Library/" + name, artist=album_artist, parent=parent, album=album
        )
        return path

    def sync(self, paths: list[Path]) -> dict[str, Any]:
        preview = self.service.preview_plex_sync(paths)
        return self.service.execute_plex_sync(
            paths, confirmation_id=str(preview["confirmation_id"])
        )


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    value = _Library(tmp_path, monkeypatch)
    try:
        yield value
    finally:
        value.service.close()


def _alan_oday(library: _Library) -> Path:
    library.artist("a277544", title="Dan O'Day", guid=MBID_GUID, local_title=ALAN)
    return library.track(
        "t1", f"{ALAN} - Undercover Angel.mp3", album_artist=ALAN, parent="a277544"
    )


def test_plex_sync_unmatches_a_near_name_agent_match_of_a_different_track(library) -> None:  # type: ignore[no-untyped-def]
    path = _alan_oday(library)

    result = library.sync([path])

    assert library.plex.unmatched == ["a277544"]
    # The direct Album Artist edit was tried first; Plex kept the agent's title.
    assert any("artist.title.value" in update for update in library.plex.updates)
    assert result["plex_artist_agent_unmatched_count"] == 1
    assert result["plex_artist_mismatch_count"] == 0
    (report,) = result["plex_artist_mismatch_items"]
    assert report["action"] == "unmatched"
    assert report["plex_artist_before"] == "Dan O'Day"
    assert report["plex_guid_before"] == MBID_GUID
    assert report["plex_artist_after"] == ALAN
    assert report["paths"] == [str(path)]
    assert result["verification"]["counts"]["synchronized"] == 1
    assert result["attention_items"] == []
    assert result["repaired_paths"] == [str(path)]
    assert result["field_repaired_paths"]["album_artist"] == [str(path)]


def test_full_auto_post_apply_runs_the_same_artist_check(library) -> None:  # type: ignore[no-untyped-def]
    path = _alan_oday(library)
    events: list[dict[str, Any]] = []

    combined = library.service._automatic_plex_after_full_auto(
        stable_paths=[path],
        renamed_paths=[],
        scan_roots=None,
        event_callback=events.append,
        is_cancelled=None,
    )

    assert combined is not None
    assert library.plex.unmatched == ["a277544"]
    assert combined["plex_artist_agent_unmatched_count"] == 1
    assert [item["action"] for item in combined["plex_artist_mismatch_items"]] == ["unmatched"]
    assert combined["verification"]["counts"]["synchronized"] == 1


def test_a_mixed_near_name_container_is_reported_only(library) -> None:  # type: ignore[no-untyped-def]
    library.artist("a90", title="Mama Cass", guid=PLEX_GUID, local_title="Mama Cass")
    cass = library.track(
        "t1",
        "Cass Elliot - Make Your Own Kind of Music.mp3",
        album_artist="Cass Elliot",
        parent="a90",
        album="Make Your Own Kind of Music",
    )
    library.track(
        "t2",
        "Mama Cass - Dream a Little Dream of Me.mp3",
        album_artist="Mama Cass",
        parent="a90",
        album="Dream a Little Dream",
    )

    result = library.sync([cass])

    assert library.plex.unmatched == []
    assert result["plex_artist_agent_unmatched_count"] == 0
    (report,) = result["plex_artist_mismatch_items"]
    assert report["action"] == "reported"
    assert report["reason"] == "mixed_container"
    assert report["plex_artist_after"] == "Mama Cass"
    assert result["verification"]["counts"]["different"] == 1
    (attention,) = result["attention_items"]
    assert attention["kind"] == "plex_artist_mismatch"
    assert "Mama Cass" in attention["message"] and "Cass Elliot" in attention["message"]
    # 0.9.7: only the artist differs; the reason in plain words and what can work.
    assert "also differs" not in attention["message"]
    assert "also holds songs tagged with other artists" in attention["message"]
    assert attention["steps"] == ["review_tags", "keep_plex_artist"]


@pytest.mark.parametrize(
    ("expected", "plex_title"),
    [
        ("The B-52's", "The B\u201052\u2019s"),
        ("AC/DC", "AC\u2044DC"),
    ],
)
def test_typographic_spellings_of_one_artist_are_never_unmatched(  # type: ignore[no-untyped-def]
    library, expected: str, plex_title: str
) -> None:
    library.artist("a52", title=plex_title, guid=PLEX_GUID, local_title=expected)
    path = library.track("t1", "Band - Song.mp3", album_artist=expected, parent="a52")

    result = library.sync([path])

    assert library.plex.unmatched == []
    assert result["plex_artist_mismatch_items"] == []
    assert result["verification"]["counts"]["synchronized"] == 1


def test_a_various_artists_container_is_reported_never_unmatched(library) -> None:  # type: ignore[no-untyped-def]
    library.artist("a1", title="Various Artists", guid=PLEX_GUID, local_title="Various Artists")
    path = library.track("t1", f"{ALAN} - Skybird.mp3", album_artist=ALAN, parent="a1")

    result = library.sync([path])

    assert library.plex.unmatched == []
    (report,) = result["plex_artist_mismatch_items"]
    assert (report["action"], report["reason"]) == ("reported", "various_artists_container")


def test_a_still_different_album_artist_under_a_local_artist_stays_an_ordinary_difference(  # type: ignore[no-untyped-def]
    library,
) -> None:
    library.artist("a7", title="Frou Frou", guid="local://7", local_title="Frou Frou")
    path = library.track("t1", f"{ALAN} - Undercover Angel.mp3", album_artist=ALAN, parent="a7")

    result = library.sync([path])

    assert library.plex.unmatched == []
    assert result["plex_artist_mismatch_items"] == []
    (attention,) = result["attention_items"]
    assert "kind" not in attention
    assert "album artist" in attention["message"]


@pytest.mark.parametrize(
    ("expected", "current", "same"),
    [
        (ALAN, "Dan O'Day", False),
        ("Cass Elliot", "Mama Cass", False),
        ("Stairsteps", "The Five Stairsteps", False),
        ("Mark-Almond", "C l i m a t e", False),
        (ALAN, "Alan O'Day", True),
        ("The B-52's", "The B\u201052\u2019s", True),
        ("AC/DC", "AC\u2044DC", True),
        ("Mark-Almond", "Mark\u2013Almond", True),
        ("Simon & Garfunkel", "Simon and Garfunkel", True),
        ("  Alan   O'Day ", "alan o'day", True),
        ("Various Artists", "Various Artists", True),
        ("Various Artists", "Frou Frou", False),
    ],
)
def test_artist_identity_is_exact_after_folding(expected: str, current: str, same: bool) -> None:
    assert plex_artist_names_same_identity(expected, current) is same


@pytest.mark.parametrize(
    ("guid", "matched"),
    [
        (PLEX_GUID, True),
        (MBID_GUID, True),
        ("com.plexapp.agents.lastfm://Dan%20O%27Day?lang=en", True),
        ("com.plexapp.agents.plexmusic://gracenote/artist/1", True),
        ("local://277544", False),
        ("tv.plex.agents.none://277544", False),
        ("com.plexapp.agents.none://277544", False),
        ("com.plexapp.agents.localmedia://277544", False),
        (None, False),
    ],
)
def test_online_agent_matches_include_musicbrainz_guids(guid: str | None, matched: bool) -> None:
    assert PlexArtist(rating_key="1", title="Dan O'Day", guid=guid).agent_matched is matched
