"""v0.7.62: the Plex client's artist-repair requests and the auditor's read-only pieces."""

from __future__ import annotations

import json
import os
from collections import Counter
from collections.abc import Mapping
from pathlib import PurePath, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from beatneat.application.artist_names import (
    LibraryRow,
    LibrarySpellings,
    build_model,
)
from beatneat.application.plex_artist_audit import (
    IdentityResolver,
    InventoryIndex,
    InventoryTrack,
    expected_album_artist,
    track_facts,
)
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexNotFoundError,
    PlexTrackMembership,
)
from beatneat.automation.service import _plex_album_artist_value
from beatneat.domain.artist_names import PlexArtistItem

HYPHEN = chr(0x2010)
JAY = "Jay" + HYPHEN + "Z"


class Transport:
    def __init__(self, pages: list[list[dict[str, Any]]] | None = None) -> None:
        self.pages = pages or []
        self.requests: list[tuple[str, str, dict[str, list[str]], dict[str, str]]] = []
        self.metadata: dict[str, dict[str, Any]] = {}

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        self.requests.append((method, parsed.path, parse_qs(parsed.query), dict(headers)))
        if method != "GET":
            return b""
        if parsed.path.startswith("/library/metadata/") and "allLeaves" not in parsed.path:
            ids = parsed.path.split("/")[3].split(",")
            found = [self.metadata[key] for key in ids if key in self.metadata]
            if not found:
                raise PlexNotFoundError("Plex rejected the request with HTTP 404.")
            return json.dumps({"MediaContainer": {"Metadata": found}}).encode()
        index = int(headers.get("X-Plex-Container-Start", "0")) // max(
            1, int(headers.get("X-Plex-Container-Size", "1"))
        )
        page = self.pages[index] if index < len(self.pages) else []
        return json.dumps({"MediaContainer": {"Metadata": page}}).encode()


def _track(key: str, artist: str, file: str = "/music/a.mp3") -> dict[str, Any]:
    return {
        "ratingKey": key,
        "grandparentRatingKey": artist,
        "parentRatingKey": "9",
        "type": "track",
        "Media": [{"Part": [{"file": file}]}],
    }


def test_artist_details_read_titles_exactly_with_their_locks() -> None:
    transport = Transport()
    transport.metadata = {
        "1": {
            "ratingKey": "1",
            "type": "artist",
            "title": "Two  Spaces",
            "titleSort": "Spaces, Two",
            "guid": "plex://artist/1",
            "Field": [{"name": "title", "locked": True}, {"name": "thumb", "locked": True}],
        },
        "2": {"ratingKey": "2", "type": "artist", "title": JAY, "guid": "local://2"},
        "3": {"ratingKey": "3", "type": "album", "title": "Not an artist"},
    }
    client = PlexClient("http://127.0.0.1:32400", transport=transport)
    details = {item.rating_key: item for item in client.read_artist_details(["1", "2", "3", "4"])}
    assert set(details) == {"1", "2"}
    assert details["1"].title == "Two  Spaces" and details["1"].title_sort == "Spaces, Two"
    assert details["1"].title_locked and not details["1"].title_sort_locked
    assert details["1"].agent_matched and not details["2"].agent_matched
    assert details["2"].title_sort is None
    query = transport.requests[0][2]
    assert query["includeFields"] == ["ratingKey,title,titleSort,guid,type,name,locked"]


def test_track_membership_pages_until_a_short_page_and_fails_on_a_repeat() -> None:
    pages = [[_track("1", "10"), _track("2", "10")], [_track("3", "11")]]
    client = PlexClient("http://127.0.0.1:32400", transport=Transport(pages))
    tracks = client.list_track_membership("1", page_size=2)
    assert [(track.rating_key, track.artist_rating_key) for track in tracks] == [
        ("1", "10"),
        ("2", "10"),
        ("3", "11"),
    ]
    repeating = Transport([[_track("1", "10"), _track("2", "10")]] * 2)
    with pytest.raises(PlexIntegrationError, match="repeated"):
        PlexClient("http://127.0.0.1:32400", transport=repeating).list_track_membership(
            "1", page_size=2
        )
    with pytest.raises(ValueError, match="between 1 and 1000"):
        client.list_track_membership("1", page_size=0)


def test_artist_membership_is_complete_or_fails_closed() -> None:
    full = [_track(str(index), "7") for index in range(1_000)]
    transport = Transport([full, [_track("x", "7")]])
    client = PlexClient("http://127.0.0.1:32400", transport=transport)
    assert len(client.list_artist_membership("7")) == 1_001
    with pytest.raises(PlexIntegrationError, match="complete bounded"):
        PlexClient(
            "http://127.0.0.1:32400", transport=Transport([full, full])
        ).list_artist_membership("7", max_tracks=1_000)
    pathless = Transport([[{"ratingKey": "1", "type": "track"}]])
    with pytest.raises(PlexIntegrationError, match="omitted a physical path"):
        PlexClient("http://127.0.0.1:32400", transport=pathless).list_artist_membership("7")


def test_artist_title_edits_and_matches_send_exactly_what_they_name() -> None:
    transport = Transport()
    client = PlexClient("http://127.0.0.1:32400", transport=transport)
    client.edit_artist_title("1", "185471", title=JAY, lock=True)
    client.edit_artist_title(
        "1", "185471", title="The Band", lock=False, title_sort="Band, The", title_sort_lock=True
    )
    client.edit_artist_title("1", "185471", title="X", lock=True, title_sort_lock=False)
    client.match_item("185471", guid="plex://artist/5d07", name="JAY")
    (first, second, third, fourth) = transport.requests
    assert (first[0], first[1]) == ("PUT", "/library/sections/1/all")
    assert first[2] == {
        "type": ["8"],
        "id": ["185471"],
        "title.value": [JAY],
        "title.locked": ["1"],
    }
    assert second[2]["titleSort.value"] == ["Band, The"] and second[2]["titleSort.locked"] == ["1"]
    assert second[2]["title.locked"] == ["0"]
    assert third[2]["titleSort.locked"] == ["0"] and "titleSort.value" not in third[2]
    assert fourth[1] == "/library/metadata/185471/match"
    assert fourth[2] == {"guid": ["plex://artist/5d07"], "name": ["JAY"]}
    for guid in ("local://1", "", "plex://artist/a b"):
        with pytest.raises(ValueError, match="online agent guid"):
            client.match_item("1", guid=guid, name="x")
    with pytest.raises(ValueError):
        client.edit_artist_title("1", "185471", title=" ", lock=True)
    with pytest.raises(ValueError):
        client.edit_artist_title("1", "../1", title="x", lock=True)


@pytest.mark.parametrize(
    ("album_artist", "artist"),
    [
        ("Various Artists", "Patsy Cline"),
        ("Patsy Cline", "Patsy Cline feat. X"),
        (None, "Patsy Cline"),
        ("various artist", None),
        ("  Spaced   Name ", None),
        (None, None),
    ],
)
def test_the_expected_album_artist_is_plex_syncs(
    album_artist: str | None, artist: str | None
) -> None:
    assert expected_album_artist(album_artist, artist) == _plex_album_artist_value(
        album_artist, artist
    )


def test_a_compilation_original_keeps_various_artists() -> None:
    assert expected_album_artist("Various Artists", "Patsy Cline", various_original=True) == (
        "Various Artists"
    )


class Mapper:
    def to_windows(self, plex_path: str) -> PurePath | None:
        parts = PurePosixPath(plex_path).parts
        if parts[:2] != ("/", "music"):
            return None
        return PureWindowsPath("C:/Music", *parts[2:])


def test_track_facts_name_identities_and_why_a_track_is_unknown() -> None:
    library = LibrarySpellings(
        rows=[
            LibraryRow(1, r"C:\Music\a.mp3", "Jay-Z", JAY, None),
            LibraryRow(2, r"C:\Music\b.mp3", JAY, JAY, None),
            LibraryRow(3, r"C:\Music\c.mp3", JAY, JAY, None),
        ],
        counts={
            "artist": Counter({JAY: 2, "Jay-Z": 1}),
            "album_artist": Counter({JAY: 3}),
        },
        rows_by_value={},
    )
    model = build_model(
        library=library,
        plex_items=[PlexArtistItem("185471", "JA" + chr(0x178) + "-Z", "plex://artist/1")],
    )
    resolver = IdentityResolver(model)
    inventory = InventoryIndex()
    for name, album_artist, artist in (
        ("a.mp3", "Jay-Z", "Jay-Z"),
        ("b.mp3", "Jay-Z feat. Beyonce", "Jay-Z feat. Beyonce"),
        ("c.mp3", None, None),
        ("d.mp3", "Various Artists", "Unknown"),
    ):
        path = PureWindowsPath("C:/Music", name)
        inventory.by_path[os.path.normcase(os.path.abspath(str(path)))] = InventoryTrack(
            record_id=1,
            path=str(path),
            artist=artist,
            album_artist=album_artist,
            album="A",
            date=None,
        )
    facts = track_facts(
        [
            PlexTrackMembership("1", "9", "8", ("/music/a.mp3",)),
            PlexTrackMembership("2", "9", "8", ("/music/b.mp3",)),
            PlexTrackMembership("3", "9", "8", ("/music/c.mp3",)),
            PlexTrackMembership("4", "9", "8", ("/music/e.mp3",)),
            PlexTrackMembership("5", "9", "8", ("/elsewhere/f.mp3",)),
            PlexTrackMembership("6", "9", "8", ("/music/d.mp3",)),
        ],
        inventory=inventory,
        resolver=resolver,
        mapper=Mapper(),
    )
    by_key = {fact.rating_key: fact for fact in facts}
    assert by_key["1"].identity == "jayz" and by_key["1"].value == "Jay-Z"
    assert by_key["2"].identity == "jayz"  # the featured credit's primary act
    assert by_key["3"].unknown_reason == "untagged"
    assert by_key["4"].unknown_reason == "not_in_inventory"
    assert by_key["5"].unknown_reason == "outside_mapping"
    assert by_key["6"].identity == "unknownartist"
    assert resolver.identities["jayz"].canonical == JAY
    assert resolver.identities["unknownartist"].generic is True


def test_the_inventory_index_reads_compilation_originals_for_all_or_some_files(
    tmp_path: PurePath,
) -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from beatneat.application.plex_artist_audit import read_inventory_index
    from beatneat.application.release_policy import VA_ORIGINAL_MARKER

    engine = create_engine(f"sqlite:///{tmp_path}/minimal.sqlite3")
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE inventory_records (id INTEGER PRIMARY KEY, path TEXT, "
                "normalized_path TEXT, artist TEXT, album_artist TEXT, album TEXT, date TEXT, "
                "year INTEGER, status TEXT, filename TEXT DEFAULT 'a.mp3')"
            )
        )
        connection.execute(text("CREATE TABLE scan_roots (path TEXT, recursive BOOLEAN)"))
        connection.execute(
            text(
                "CREATE TABLE identification_candidates (id INTEGER PRIMARY KEY, "
                "inventory_record_id INTEGER, status TEXT, query_summary TEXT)"
            )
        )
        for record, name, album_artist, status in (
            (1, "c:/music/a.mp3", "Various Artists", "ok"),
            (2, "c:/music/b.mp3", "Various Artists", "ok"),
            (3, "c:/music/c.mp3", "Gone", "unavailable"),
        ):
            connection.execute(
                text(
                    "INSERT INTO inventory_records (id, path, normalized_path, artist, "
                    "album_artist, album, year, status) VALUES (:id, :path, :path, "
                    "'Patsy Cline', :album_artist, 'Hits', 1961, :status)"
                ),
                {"id": record, "path": name, "album_artist": album_artist, "status": status},
            )
        connection.execute(
            text("INSERT INTO identification_candidates VALUES (1, 1, 'applied', :summary)"),
            {"summary": f"evidence; {VA_ORIGINAL_MARKER}; more"},
        )
        connection.execute(
            text("INSERT INTO identification_candidates VALUES (2, 2, 'proposed', :summary)"),
            {"summary": VA_ORIGINAL_MARKER},
        )
    factory = sessionmaker(engine)
    every = read_inventory_index(factory)
    assert set(every.by_path) == {"c:/music/a.mp3", "c:/music/b.mp3"}
    assert every.by_path["c:/music/a.mp3"].various_original is True
    assert every.by_path["c:/music/a.mp3"].expected_album_artist == "Various Artists"
    assert every.by_path["c:/music/b.mp3"].expected_album_artist == "Patsy Cline"
    assert every.by_path["c:/music/a.mp3"].date == "1961"
    some = read_inventory_index(factory, normalized_paths=["c:/music/a.mp3", "x"])
    assert set(some.by_path) == {"c:/music/a.mp3"}
    assert some.by_path["c:/music/a.mp3"].various_original is True
    engine.dispose()
