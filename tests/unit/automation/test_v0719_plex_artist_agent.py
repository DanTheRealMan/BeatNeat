"""v0.7.19: a Plex artist that the online agent matched to an unrelated artist is detected.

Example: a Plex-only plex.sync set three tracks' album artist to their tag
"Mark-Almond". Plex created a new artist for it and its online music agent matched that artist to
"C l i m a t e" (guid plex://artist/...), so Plex listed the tracks under "C l i m a t e" while
the tool reported every track synchronized. Unmatching the artist restored "Mark-Almond".
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from beatneat.application.plex_integration import (
    PlexArtist,
    PlexClient,
    plex_artist_names_same_identity,
)
from beatneat.automation.service import AutomationService, _combine_plex_lane_results
from beatneat.config import AppPaths, UserSettings

AGENT_GUID = "plex://artist/6840a9781b66b183452e255d"
EN_DASH = chr(0x2013)


class _Mapper:
    def __init__(self, root: Path) -> None:
        self.root = root

    def to_plex(self, source: Path | str) -> str:
        return "/music/" + "/".join(Path(source).relative_to(self.root).parts)

    def to_windows(self, plex_path: str) -> PurePath | None:
        parts = PurePosixPath(plex_path).parts
        return self.root.joinpath(*parts[2:]) if parts[:2] == ("/", "music") else None


class _Plex:
    """A fake Plex server with tracks, artists and the unmatch command."""

    def __init__(self) -> None:
        self.tracks: dict[str, dict[str, str]] = {}
        self.artists: dict[str, dict[str, str]] = {}
        self.unmatched: list[str] = []

    def add_track(
        self, key: str, path: str, *, artist: str, album_artist: str, parent: str
    ) -> None:
        self.tracks[key] = {
            "file": path,
            "title": Path(path).stem.split(" - ", 1)[-1],
            "artist": artist,
            "album_artist": album_artist,
            "parent": parent,
        }

    def _track(self, key: str) -> dict[str, Any]:
        track = self.tracks[key]
        return {
            "ratingKey": key,
            "type": "track",
            "title": track["title"],
            "originalTitle": track["artist"],
            "grandparentTitle": track["album_artist"],
            "grandparentRatingKey": track["parent"],
            "parentTitle": "Mark-Almond",
            "parentRatingKey": f"album-{track['parent']}",
            "year": 1971,
            "Media": [{"Part": [{"file": track["file"]}]}],
        }

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        parts = parsed.path.strip("/").split("/")
        metadata: list[dict[str, Any]]
        if method == "PUT" and parts[:2] == ["library", "metadata"] and parts[3] == "unmatch":
            artist = self.artists[parts[2]]
            artist["title"] = artist["local_title"]
            artist["guid"] = f"tv.plex.agents.none://{parts[2]}"
            self.unmatched.append(parts[2])
            return b""
        assert method == "GET", url
        if parsed.path == "/library/sections/1/all":
            wanted = query.get("file", [None])[0]
            metadata = [
                self._track(key)
                for key, track in self.tracks.items()
                if wanted is None or track["file"] == wanted
            ]
        elif parts[:2] == ["library", "metadata"] and len(parts) == 4:
            assert parts[3] == "allLeaves", url
            metadata = [
                self._track(key)
                for key, track in self.tracks.items()
                if track["parent"] == parts[2]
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


def _record(path: Path, *, artist: str, album_artist: str | None) -> SimpleNamespace:
    stat = path.stat()
    return SimpleNamespace(
        path=path,
        title=path.stem.split(" - ", 1)[-1],
        artist=artist,
        album_artist=album_artist,
        album="Mark-Almond",
        date="1971",
        year=1971,
        artwork_count=0,
        status="ok",
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
    )


class _Library:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path / "library"
        self.folder = self.root / "Unfiled"
        self.folder.mkdir(parents=True)
        self.records: dict[str, SimpleNamespace] = {}
        self.plex = _Plex()
        self.service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
        settings = UserSettings(
            plex_enabled=True,
            plex_credential_ref="keyring:synthetic",
            plex_library_key="1",
            plex_windows_root=str(self.root),
            plex_server_root="/music",
        )
        client = PlexClient("http://127.0.0.1:32400", transport=self.plex)
        mapper = _Mapper(self.root)
        monkeypatch.setattr(
            self.service, "_configured_plex", lambda **_kwargs: (settings, client, mapper)
        )
        # The confirmed preview is reused only while the saved settings are unchanged.
        monkeypatch.setattr(self.service, "_settings", lambda: settings)

        def inventory(paths: list[Path], **_kwargs: object) -> list[SimpleNamespace]:
            records = []
            for path in paths:
                record = self.records.get(str(Path(path)).casefold())
                if record is None:
                    raise ValueError(f"Unknown inventory path: {path}")
                records.append(record)
            return records

        monkeypatch.setattr(self.service, "_inventory_records", inventory)

    def track(
        self,
        key: str,
        name: str,
        *,
        artist: str = "Mark-Almond",
        album_artist: str | None = "Mark-Almond",
        plex_parent: str = "a21",
        in_inventory: bool = True,
    ) -> Path:
        path = self.folder / name
        path.write_bytes(b"synthetic " + name.encode())
        if in_inventory:
            self.records[str(path).casefold()] = _record(
                path, artist=artist, album_artist=album_artist
            )
        # Track fields in Plex already equal the tags: the tracks themselves are synchronized.
        plex_album_artist = album_artist or artist
        if plex_album_artist.casefold() == "various artists" and artist != plex_album_artist:
            plex_album_artist = artist
        self.plex.add_track(
            key,
            "/music/Unfiled/" + name,
            artist=artist,
            album_artist=plex_album_artist,
            parent=plex_parent,
        )
        return path

    def artist(self, key: str, *, title: str, guid: str, local_title: str) -> None:
        self.plex.artists[key] = {"title": title, "guid": guid, "local_title": local_title}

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


def _three_mark_almond_tracks(library: _Library) -> list[Path]:
    return [
        library.track("t1", "Mark-Almond - The City.mp3"),
        library.track("t2", "Mark-Almond - Friends.mp3"),
        library.track("t3", "Mark-Almond - Journey.mp3"),
    ]


def test_an_agent_matched_unrelated_artist_is_unmatched_and_reverified(library) -> None:  # type: ignore[no-untyped-def]
    paths = _three_mark_almond_tracks(library)
    library.artist(
        "a21", title="C l i m a t e", guid=AGENT_GUID, local_title=f"Mark{EN_DASH}Almond"
    )
    mutations_before = library.service._plex_mutation_coordinator.snapshot()["mutation_count"]

    result = library.sync(paths)

    assert library.plex.unmatched == ["a21"]
    assert result["plex_artist_agent_unmatched_count"] == 1
    assert result["plex_artist_mismatch_count"] == 0
    (report,) = result["plex_artist_mismatch_items"]
    assert report["action"] == "unmatched"
    assert report["plex_artist_before"] == "C l i m a t e"
    assert report["plex_guid_before"] == AGENT_GUID
    assert report["plex_artist_after"] == f"Mark{EN_DASH}Almond"
    assert report["plex_guid_after"].startswith("tv.plex.agents.none://")
    assert sorted(report["paths"]) == sorted(str(path) for path in paths)
    assert result["verification"]["counts"]["synchronized"] == 3
    assert result["attention_items"] == []
    assert result["status"] == "accepted"
    # The unmatch went through the shared Plex write coordinator.
    snapshot = library.service._plex_mutation_coordinator.snapshot()
    assert snapshot["mutation_count"] == mutations_before + 1


@pytest.mark.parametrize("stranger", ["other_artist", "not_in_inventory"])
def test_a_mixed_artist_container_is_reported_and_never_unmatched(library, stranger) -> None:  # type: ignore[no-untyped-def]
    paths = _three_mark_almond_tracks(library)
    library.track(
        "t4",
        "Climate - Lost.mp3",
        artist="C l i m a t e",
        album_artist="C l i m a t e",
        in_inventory=stranger == "other_artist",
    )
    library.artist(
        "a21", title="C l i m a t e", guid=AGENT_GUID, local_title=f"Mark{EN_DASH}Almond"
    )

    result = library.sync(paths)

    assert library.plex.unmatched == []
    assert result["plex_artist_agent_unmatched_count"] == 0
    assert result["plex_artist_mismatch_count"] == 1
    (report,) = result["plex_artist_mismatch_items"]
    assert report["action"] == "reported"
    assert report["reason"] == (
        "mixed_container" if stranger == "other_artist" else "container_has_unknown_tracks"
    )
    assert result["verification"]["counts"] == {
        "synchronized": 0,
        "different": 3,
        "not_in_plex": 0,
    }
    attention = result["attention_items"]
    assert {item["kind"] for item in attention} == {"plex_artist_mismatch"}
    assert all("C l i m a t e" in item["message"] for item in attention)
    item = result["verification"]["items"][0]
    assert item["differences"]["album_artist"] == ["Mark-Almond", "C l i m a t e"]
    assert item["plex_artist_mismatch"]["reason"] == report["reason"]


def test_a_local_artist_identity_is_reported_only(library) -> None:  # type: ignore[no-untyped-def]
    paths = _three_mark_almond_tracks(library)
    library.artist("a21", title="C l i m a t e", guid="local://21", local_title="C l i m a t e")

    result = library.sync(paths)

    assert library.plex.unmatched == []
    (report,) = result["plex_artist_mismatch_items"]
    assert report["action"] == "reported"
    assert report["reason"] == "not_an_online_agent_match"
    assert result["plex_artist_mismatch_count"] == 1


def test_various_artists_is_never_unmatched_and_related_names_pass(library) -> None:  # type: ignore[no-untyped-def]
    compilation = library.track(
        "t5",
        "Various Artists - Theme.mp3",
        artist="Various Artists",
        album_artist="Various Artists",
        plex_parent="a30",
    )
    library.artist("a30", title="Frou Frou", guid=AGENT_GUID, local_title="Various Artists")
    related = _three_mark_almond_tracks(library)
    library.artist("a21", title=f"Mark{EN_DASH}Almond", guid=AGENT_GUID, local_title="Mark-Almond")

    result = library.sync([compilation, *related])

    assert library.plex.unmatched == []
    (report,) = result["plex_artist_mismatch_items"]
    assert report["reason"] == "various_artists_expected"
    assert report["paths"] == [str(compilation)]
    assert result["verification"]["counts"]["synchronized"] == 3


def test_the_check_respects_cancellation(library) -> None:  # type: ignore[no-untyped-def]
    paths = _three_mark_almond_tracks(library)
    library.artist(
        "a21", title="C l i m a t e", guid=AGENT_GUID, local_title=f"Mark{EN_DASH}Almond"
    )
    comparison = library.service.compare_plex(paths, verify_artwork_content=False)
    client = library.service._configured_plex()[1]

    verification, unmatched, reports = library.service._verify_plex_artist_containers(
        client,
        _Mapper(library.root),
        comparison,
        fields_for_item=lambda _item: {"album_artist", "album", "artist"},
        is_cancelled=lambda: True,
        tracker=SimpleNamespace(emit=lambda *_a, **_k: None),  # type: ignore[arg-type]
        allowed_fields_by_path={},
    )

    assert (unmatched, reports) == (0, [])
    assert verification["counts"] == comparison["counts"]
    # 0.9.9: the artists were not looked at, and the result says so.
    assert [item["not_compared"] for item in verification["items"]] == [
        {"artist": "no_answer"} for _path in paths
    ]
    assert library.plex.unmatched == []


def test_artist_only_authority_reports_instead_of_unmatching(library) -> None:  # type: ignore[no-untyped-def]
    paths = _three_mark_almond_tracks(library)
    library.artist(
        "a21", title="C l i m a t e", guid=AGENT_GUID, local_title=f"Mark{EN_DASH}Almond"
    )
    comparison = library.service.compare_plex(paths, verify_artwork_content=False)
    client = library.service._configured_plex()[1]

    _verification, unmatched, reports = library.service._verify_plex_artist_containers(
        client,
        _Mapper(library.root),
        comparison,
        fields_for_item=lambda _item: {"artist"},
        is_cancelled=None,
        tracker=SimpleNamespace(emit=lambda *_a, **_k: None),  # type: ignore[arg-type]
        allowed_fields_by_path={},
    )

    assert unmatched == 0
    assert [report["reason"] for report in reports] == ["album_artist_not_authorized"]
    assert library.plex.unmatched == []


def test_full_auto_lanes_combine_the_artist_reports() -> None:
    combined = _combine_plex_lane_results(
        {
            "repair_first": {
                "status": "accepted",
                "plex_artist_agent_unmatched_count": 1,
                "plex_artist_mismatch_items": [{"action": "unmatched"}],
            },
            "renamed": {
                "status": "attention",
                "plex_artist_agent_unmatched_count": 0,
                "plex_artist_mismatch_items": [{"action": "reported"}],
            },
        }
    )
    assert combined is not None
    assert combined["plex_artist_agent_unmatched_count"] == 1
    assert [item["action"] for item in combined["plex_artist_mismatch_items"]] == [
        "unmatched",
        "reported",
    ]


@pytest.mark.parametrize(
    ("expected", "current", "related"),
    [
        ("Mark-Almond", "C l i m a t e", False),
        ("Mark-Almond", f"Mark{EN_DASH}Almond", True),
        ("The Beatles", "Beatles", True),
        # 0.7.21: exact folded identity; containment and similarity no longer count.
        ("Stairsteps", "The Five Stairsteps", False),
        ("Simon & Garfunkel", "Simon and Garfunkel", True),
        ("Guns N Roses", "Guns N' Roses", True),
        ("Theory of a Deadman", "Theory Of A Dead Man", True),
        ("Various Artists", "Various Artists", True),
        ("Various Artists", "Frou Frou", False),
        ("Seu Jorge", "Frou Frou", False),
    ],
)
def test_artist_names_match_by_exact_folded_identity(
    expected: str, current: str, related: bool
) -> None:
    assert plex_artist_names_same_identity(expected, current) is related


def test_client_reads_artists_lists_members_and_unmatches(tmp_path: Path) -> None:
    plex = _Plex()
    plex.add_track("t1", "/music/A/One.mp3", artist="A", album_artist="A", parent="a1")
    plex.artists["a1"] = {"title": "B", "guid": AGENT_GUID, "local_title": "A"}
    client = PlexClient("http://127.0.0.1:32400", transport=plex)

    (artist,) = client.read_artists(["a1", "a1"])
    assert artist == PlexArtist(rating_key="a1", title="B", guid=AGENT_GUID)
    assert artist.agent_matched
    assert [track.rating_key for track in client.list_artist_tracks("a1")] == ["t1"]
    client.unmatch_item("a1")
    assert plex.unmatched == ["a1"]
    assert not client.read_artists(["a1"])[0].agent_matched
    with pytest.raises(ValueError, match="rating key is invalid"):
        client.unmatch_item("../a1")
