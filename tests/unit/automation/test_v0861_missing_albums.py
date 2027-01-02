"""0.8.61: Missing albums of an artist (``library.missing_albums.report``).

A fake MusicBrainz discography with every release type; the Library owns one album by its release
group id and one by its title only. The filters, the CSV's columns and quoting, Stop and Continue,
that nothing is written, and that the API, the terminal and MCP agree. Synthetic data only: the
fake answers every page, nothing reaches the network.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import select
from tests.albums_fixtures import SeedTrack, seed_tracks

from beatneat.application.missing_albums import (
    CSV_FIELDS,
    TYPE_PRESETS,
    BestEffortCache,
    missing_albums_csv,
    release_type,
    title_keys,
)
from beatneat.application.settings_profile import (
    V0861_MISSING_ALBUMS_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import AutomationService, capability_effects
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.providers.http import HttpRequest, ProviderHttpError
from beatneat.providers.musicbrainz_artist_profile import ArtistCandidate
from beatneat.providers.musicbrainz_discography import MusicBrainzDiscographyGateway

pytestmark = pytest.mark.allow_loopback

OPERATION = "library.missing_albums.report"
TOKEN = "missing-albums-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
ARTIST = "Juniper Vale"
ARTIST_ID = str(UUID(int=0xA1))
OTHER_ID = str(UUID(int=0xA2))


def _group(number: int, title: str, primary: str | None, *secondary: str, date: str = "") -> dict:
    return {
        "id": str(UUID(int=0x1000 + number)),
        "title": title,
        "primary-type": primary,
        "secondary-types": list(secondary),
        "first-release-date": date,
    }


GLASSHOUSE = _group(1, "Glasshouse", "Album", date="2019-03-01")
NORTHERN = _group(2, "Northern Shore", "Album", date="2015-06-12")
EMBER_TIDES = _group(3, "Ember Tides", "Album", date="2021")
SMALL_HOURS = _group(4, "Small Hours", "EP", date="2017-10")
EMBER = _group(5, "Ember", "Single", date="2019-01-20")
LIVE = _group(6, "Live at the Harbor", "Album", "Live", date="2022-08-01")
BEST_OF = _group(7, "The Best of Juniper Vale", "Album", "Compilation", date="2023-02-02")
SESSION = _group(8, "Radio Session", "Broadcast", date="2020-05-05")
QUOTED = _group(9, 'Songs, "Mostly" Quiet', "Album", date="2010-01-01")
FORMULA = _group(10, "=Sum of Parts", "Album")
BOOTLEG = _group(11, "Bootleg Night", "Album", date="2018-04-04")
OFFICIAL = [GLASSHOUSE, NORTHERN, EMBER_TIDES, SMALL_HOURS, EMBER, LIVE, BEST_OF, SESSION]
OFFICIAL += [QUOTED, FORMULA]


class FakeMusicBrainz:
    """Answers release-group browses from a fixed discography (bootlegs only with ``all``)."""

    requests_per_second = 1.0

    def __init__(self, groups: list[dict] | None = None) -> None:
        self.official = list(OFFICIAL if groups is None else groups)
        self.requests: list[HttpRequest] = []
        self.fail_at: int | None = None
        # A page MusicBrainz sends broken, or empty before the end; a count it claims.
        self.broken_at: int | None = None
        self.empty_at: int | None = None
        self.count: int | None = None

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        query = {key: values[0] for key, values in parse_qs(urlsplit(request.url).query).items()}
        assert urlsplit(request.url).path.endswith("/ws/2/release-group")
        assert query["artist"] == ARTIST_ID and query["fmt"] == "json"
        offset, limit = int(query["offset"]), int(query["limit"])
        if self.fail_at == offset:
            raise ProviderHttpError("down", status=503, retryable=True)
        groups = self.official + ([BOOTLEG] if query["release-group-status"] == "all" else [])
        if self.broken_at == offset:
            return {"release-groups": "not a list"}
        return {
            "release-group-count": len(groups) if self.count is None else self.count,
            "release-groups": [] if self.empty_at == offset else groups[offset : offset + limit],
        }


class MemoryCache:
    def __init__(self) -> None:
        self.entries: dict[str, dict[str, object]] = {}

    def get(self, *, provider: str, key: str, now: datetime | None = None) -> Any:
        payload = self.entries.get(key)
        return None if payload is None else type("Record", (), {"payload": payload})()

    def upsert(self, *, provider: str, key: str, payload: Any, **_values: Any) -> None:
        self.entries[key] = json.loads(json.dumps(payload))


class FakeSearch:
    def __init__(self, *candidates: ArtistCandidate) -> None:
        self.candidates = candidates
        self.names: list[str] = []

    def search_artists(self, name: str, **_values: Any) -> tuple[ArtistCandidate, ...]:
        self.names.append(name)
        return self.candidates


@pytest.fixture(autouse=True)
def _no_kept_pages() -> Iterator[None]:
    BestEffortCache.forget()
    yield
    BestEffortCache.forget()


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, list[Path]]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    root = tmp_path / "Library"
    tracks = (
        SeedTrack("Glasshouse", ARTIST, "Intro", artist=ARTIST, track=1),
        SeedTrack("Glasshouse", ARTIST, "Ember", artist=ARTIST, track=2),
        SeedTrack("Northern Shore (Remastered)", None, "Tide", artist=ARTIST, track=1),
        SeedTrack("Ember Tides", "Saltmarsh Choir", "Elsewhere", artist="Saltmarsh Choir"),
    )
    files = [root / "Juniper Vale" / f"{index:02d}.mp3" for index in range(len(tracks))]
    for index, path in enumerate(files):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"ID3synthetic" + bytes([index]) * 64)
    seed_tracks(service.session_factory, root, tracks, files=files)
    now = datetime.now(UTC)
    with service.session_factory.begin() as session:
        for path in files[:2]:
            record = session.scalars(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            ).one()
            session.add(
                IdentificationCandidateModel(
                    id=str(UUID(int=record.id)),
                    inventory_record_id=record.id,
                    provider="musicbrainz",
                    provider_release_id=str(UUID(int=0x9000)),
                    release_group_id=GLASSHOUSE["id"],
                    title=record.title,
                    artist=record.artist,
                    album=record.album,
                    status="applied",
                    retrieved_at=now,
                    rank=1,
                    confidence_score=1.0,
                    query_summary="Synthetic match",
                )
            )
    try:
        yield service, files
    finally:
        service.close()


def _sources(
    monkeypatch: pytest.MonkeyPatch,
    client: FakeMusicBrainz,
    search: FakeSearch | None = None,
    cache: MemoryCache | None = None,
) -> MemoryCache:
    store = cache or MemoryCache()
    gateway = MusicBrainzDiscographyGateway(
        http_client=client,  # type: ignore[arg-type]
        cache=store,  # type: ignore[arg-type]
        now=lambda: datetime(2026, 11, 27, tzinfo=UTC),
    )
    monkeypatch.setattr(
        AutomationService, "_missing_albums_sources", lambda _self: (gateway, search)
    )
    return store


def test_the_artists_files_out_of_reach_are_counted_apart(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.10: an album whose drive was away at the last scan is listed as missing, so the report
    says how many of the artist's files it could not see. One that is gone is only counted."""

    service, files = library
    _sources(monkeypatch, FakeMusicBrainz())

    def report() -> dict[str, Any]:
        found = service.invoke(OPERATION, {"artist": ARTIST, "artist_id": ARTIST_ID})
        return {**found, "titles": set(_titles(found))}

    before = report()
    assert "Northern Shore" not in before["titles"]
    assert before["library"]["out_of_reach_count"] == before["library"]["gone_count"] == 0
    marks = {2: UNREACHABLE_AT_SCAN_REASON, 0: MISSING_FROM_SCAN_REASON, 3: None}
    with service.session_factory.begin() as session:
        for index, reason in marks.items():
            record = session.scalars(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(files[index]))
            ).one()
            record.status, record.error_message = "unavailable", reason
    after = report()
    assert "Northern Shore" in after["titles"]
    # The other artist's file is not theirs.
    assert after["library"]["out_of_reach_count"] == after["library"]["gone_count"] == 1


def _titles(result: dict[str, Any]) -> list[str]:
    return [album["title"] for album in result["albums"]]


def _snapshot(service: AutomationService, files: list[Path]) -> tuple[object, ...]:
    with service.session_factory() as session:
        records = [
            tuple(row)
            for row in session.execute(
                select(
                    InventoryRecordModel.id,
                    InventoryRecordModel.album,
                    InventoryRecordModel.album_artist,
                    InventoryRecordModel.review_state,
                    InventoryRecordModel.modified_time_ns,
                ).order_by(InventoryRecordModel.id)
            )
        ]
        candidates = [
            tuple(row)
            for row in session.execute(
                select(
                    IdentificationCandidateModel.id,
                    IdentificationCandidateModel.status,
                    IdentificationCandidateModel.release_group_id,
                ).order_by(IdentificationCandidateModel.id)
            )
        ]
    media = [
        (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns) for path in files
    ]
    return tuple(records), tuple(candidates), tuple(media)


def test_release_types_and_title_keys() -> None:
    assert release_type("Album", ()) == "album"
    assert release_type("EP", ()) == "ep"
    # Live and Compilation decide only for an album (or no primary type).
    assert release_type("Single", ("Live",)) == "single"
    assert release_type("EP", ("Live",)) == "ep"
    assert release_type(None, ("Live",)) == "live"
    # Interviews, audiobooks, DJ-mixes and the like are Other, whatever the primary type.
    for secondary in ("Interview", "Spokenword", "Audiobook", "Audio drama", "Demo"):
        assert release_type("Album", (secondary,)) == "other", secondary
    for secondary in ("DJ-mix", "Mixtape/Street", "Remix", "Field recording"):
        assert release_type("Album", (secondary,)) == "other", secondary
    assert release_type("Album", ("Live", "Interview")) == "other"
    assert release_type("Album", ("Compilation",)) == "compilation"
    assert release_type("Album", ("Live", "Compilation")) == "live"
    assert release_type("Album", ("Soundtrack",)) == "album"
    assert release_type("Broadcast", ()) == "other"
    assert release_type(None, ()) == "other"
    assert title_keys("Northern Shore (Remastered)") >= title_keys("Northern Shore")
    assert title_keys("The Glasshouse") == title_keys("glasshouse")
    assert TYPE_PRESETS["albums_and_eps"] == ("album", "ep")


def test_the_report_groups_by_type_and_owns_by_release_group_and_by_title(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, files = library
    client = FakeMusicBrainz()
    _sources(monkeypatch, client)
    before = _snapshot(service, files)

    every = service.invoke(
        OPERATION,
        {
            "artist": ARTIST,
            "artist_id": ARTIST_ID,
            "types": ["album", "ep", "single", "live", "compilation", "other"],
            "include_owned": True,
        },
    )
    assert every["status"] == "complete" and every["complete"] is True
    assert every["artist"] == {
        "name": ARTIST,
        "musicbrainz_id": ARTIST_ID,
        "musicbrainz_name": None,
        "found_by": "given",
    }
    by_title = {album["title"]: album for album in every["albums"]}
    assert by_title["Glasshouse"]["in_library"] is True
    assert by_title["Glasshouse"]["matched_by"] == "release_group"
    assert by_title["Glasshouse"]["library_albums"] == ["Glasshouse"]
    assert by_title["Northern Shore"]["matched_by"] == "title"
    assert by_title["Northern Shore"]["library_albums"] == ["Northern Shore (Remastered)"]
    # Another artist's album of the same title does not count.
    assert by_title["Ember Tides"]["in_library"] is False
    assert by_title["Live at the Harbor"]["release_type"] == "live"
    assert by_title["The Best of Juniper Vale"]["release_type"] == "compilation"
    assert by_title["Radio Session"]["release_type"] == "other"
    assert by_title["Glasshouse"]["musicbrainz_url"].endswith(GLASSHOUSE["id"])
    assert "Bootleg Night" not in by_title
    # Grouped by release type in the report's order, then by first release date.
    assert [album["release_type"] for album in every["albums"]] == sorted(
        (album["release_type"] for album in every["albums"]),
        key=["album", "ep", "single", "live", "compilation", "other"].index,
    )
    assert _titles(every)[:3] == ['Songs, "Mostly" Quiet', "Northern Shore", "Glasshouse"]
    assert every["groups"][0] == {
        "release_type": "album",
        "label": "Albums",
        "missing": 3,
        "in_library": 2,
    }
    assert every["counts"] == {
        "release_groups_read": 10,
        "filtered_out": 0,
        "missing": 8,
        "in_library_by_release_group": 1,
        "in_library_by_title": 1,
    }
    assert every["library"] == {
        "albums": 2,
        "matched_files": 2,
        "unmatched_files": 1,
        "out_of_reach_count": 0,
        "gone_count": 0,
    }
    assert (every["read"], every["total"], every["next_offset"]) == (10, 10, None)
    assert "csv" not in every
    # Read-only: no Library record, candidate or file changed.
    assert _snapshot(service, files) == before


def test_the_filters_and_the_settings_defaults(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _files = library
    client = FakeMusicBrainz()
    _sources(monkeypatch, client)
    base = {"artist": ARTIST, "artist_id": ARTIST_ID}

    # missing_albums_types: albums and EPs, missing only.
    default = service.invoke(OPERATION, base)
    assert _titles(default) == [
        'Songs, "Mostly" Quiet',
        "Ember Tides",
        "=Sum of Parts",
        "Small Hours",
    ]
    assert default["filters"]["types"] == ["album", "ep"]
    assert default["counts"]["filtered_out"] == 4

    singles = service.invoke(OPERATION, {**base, "types": ["single", "live"]})
    assert _titles(singles) == ["Ember", "Live at the Harbor"]

    # A year range leaves out the undated release group.
    years = service.invoke(OPERATION, {**base, "year_from": 2016, "year_to": 2021})
    assert _titles(years) == ["Ember Tides", "Small Hours"]
    # 0.9.9: and counts it, of the chosen types only: nobody knows whether it belongs to the years.
    assert years["undated"] == 1 and default["undated"] == 0
    no_albums = service.invoke(OPERATION, {**base, "year_from": 2016, "types": ["ep"]})
    assert no_albums["undated"] == 0

    # Official releases only by default; all releases add the bootleg (another page set).
    every = service.invoke(OPERATION, {**base, "official_only": False})
    assert "Bootleg Night" in _titles(every)
    statuses = [
        parse_qs(urlsplit(item.url).query)["release-group-status"][0] for item in client.requests
    ]
    assert statuses == ["website-default", "all"]

    # The title match off: the unmatched album no longer owns its release group.
    strict = service.invoke(OPERATION, {**base, "title_match": False})
    assert "Northern Shore" in _titles(strict)
    service.invoke(
        "settings.update",
        {"changes": {"missing_albums_title_match": False, "missing_albums_types": "albums"}},
    )
    from_settings = service.invoke(OPERATION, base)
    assert _titles(from_settings) == [
        'Songs, "Mostly" Quiet',
        "Northern Shore",
        "Ember Tides",
        "=Sum of Parts",
    ]
    # Every page came from the cache after the first read of each status.
    assert len(client.requests) == 2

    for refused in (
        {**base, "types": ["album", "bootleg"]},
        {**base, "types": []},
        {**base, "year_from": 2020, "year_to": 2010},
        {**base, "year_from": 99},
        {**base, "offset": 50},
        {**base, "artist_id": "not an id"},
        {"artist": " "},
    ):
        with pytest.raises(ValueError):
            service.invoke(OPERATION, refused)


def test_the_csv_columns_and_quoting(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _files = library
    _sources(monkeypatch, FakeMusicBrainz())
    result = service.invoke(
        OPERATION,
        {"artist": ARTIST, "artist_id": ARTIST_ID, "csv_output": True, "include_owned": True},
    )
    text = result["csv"]
    assert text.splitlines()[0] == ",".join(CSV_FIELDS)
    rows = list(csv.DictReader(io.StringIO(text)))
    assert [row["title"].lstrip("'") for row in rows] == _titles(result)
    quoted = next(row for row in rows if row["title"].startswith("Songs"))
    assert quoted["title"] == 'Songs, "Mostly" Quiet'
    assert '"Songs, ""Mostly"" Quiet"' in text
    # A cell a spreadsheet would read as a formula starts with an apostrophe.
    assert any(row["title"] == "'=Sum of Parts" for row in rows)
    owned = next(row for row in rows if row["title"] == "Northern Shore")
    assert (owned["in_library"], owned["matched_by"], owned["library_albums"]) == (
        "yes",
        "title",
        "Northern Shore (Remastered)",
    )
    missing = next(row for row in rows if row["title"] == "Small Hours")
    assert missing == {
        "artist": ARTIST,
        "release_type": "ep",
        "title": "Small Hours",
        "first_release_date": "2017-10",
        "primary_type": "EP",
        "secondary_types": "",
        "release_group_id": SMALL_HOURS["id"],
        "musicbrainz_url": f"https://musicbrainz.org/release-group/{SMALL_HOURS['id']}",
        "in_library": "no",
        "matched_by": "",
        "library_albums": "",
    }
    assert missing_albums_csv(ARTIST, []) == ",".join(CSV_FIELDS) + "\r\n"


def test_stop_leaves_no_export_and_continue_goes_on_from_the_cache(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _files = library
    fillers = [
        _group(100 + number, f"Single {number:03d}", "Single", date="2000") for number in range(140)
    ]
    client = FakeMusicBrainz([*OFFICIAL, *fillers])
    _sources(monkeypatch, client)
    base = {"artist": ARTIST, "artist_id": ARTIST_ID, "csv_output": True, "types": ["single"]}
    pages: list[tuple[int, int]] = []

    def stop_after_first_page() -> bool:
        return bool(pages)

    stopped = service.missing_albums_report(
        **{key: value for key, value in base.items()},
        is_cancelled=stop_after_first_page,
        progress=lambda done, total, _text: pages.append((done, total)),
    )
    assert pages == [(100, 150)]
    assert stopped["status"] == "stopped" and stopped["complete"] is False
    assert (stopped["read"], stopped["total"], stopped["next_offset"]) == (100, 150, 100)
    assert "csv" not in stopped and "No CSV" in stopped["csv_note"]
    assert len(stopped["albums"]) == 91  # Ember and 90 fillers on the first page

    rest = service.invoke(OPERATION, {**base, "offset": 100})
    assert rest["status"] == "complete" and len(rest["albums"]) == 50
    assert "csv" not in rest  # it did not start at the first release group
    assert len(client.requests) == 2

    whole = service.invoke(OPERATION, base)
    assert len(client.requests) == 2  # both pages from the cache
    assert whole["status"] == "complete" and len(whole["albums"]) == 141
    assert len(list(csv.DictReader(io.StringIO(whole["csv"])))) == 141

    # A provider failure stops the run, which exports nothing.
    client.fail_at = 0
    failed = service.invoke(OPERATION, {**base, "official_only": False})
    assert failed["status"] == "stopped" and failed["next_offset"] == 0
    assert "csv" not in failed and failed["stop_reason"]


def test_the_artist_is_found_by_search_or_offered_as_a_choice(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _files = library
    client = FakeMusicBrainz()
    search = FakeSearch(
        ArtistCandidate(artist_id=ARTIST_ID, name="Juniper Vale", score=100),
        ArtistCandidate(artist_id=OTHER_ID, name="Juniper Vale Trio", score=80),
    )
    _sources(monkeypatch, client, search)
    found = service.invoke(OPERATION, {"artist": "juniper vale"})
    assert found["artist"]["found_by"] == "search"
    assert found["artist"]["musicbrainz_id"] == ARTIST_ID
    assert search.names == ["juniper vale"]

    twins = FakeSearch(
        ArtistCandidate(artist_id=ARTIST_ID, name="Juniper Vale", disambiguation="folk band"),
        ArtistCandidate(artist_id=OTHER_ID, name="Juniper Vale", disambiguation="DJ"),
    )
    _sources(monkeypatch, client, twins)
    requests = len(client.requests)
    choose = service.invoke(OPERATION, {"artist": ARTIST, "csv_output": True})
    assert choose["status"] == "choose_artist" and choose["albums"] == []
    assert [item["disambiguation"] for item in choose["candidates"]] == ["folk band", "DJ"]
    assert "csv" not in choose
    assert len(client.requests) == requests  # no discography is read before a choice


def test_the_interfaces_agree(
    library: tuple[AutomationService, list[Path]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    service, _files = library
    cache = _sources(monkeypatch, FakeMusicBrainz())
    arguments = {"artist": ARTIST, "artist_id": ARTIST_ID, "types": ["album", "ep"]}
    direct = service.invoke(OPERATION, {**arguments, "csv_output": True})

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(
            "/v1/library/missing-albums/report",
            json={**arguments, "csv_output": True},
            headers=HEADERS,
        )
        assert response.status_code == 200, response.text
        assert response.json()["albums"] == direct["albums"]
        assert response.json()["csv"] == direct["csv"]
        refused = client.post(
            "/v1/library/missing-albums/report",
            json={"artist": ARTIST, "types": ["bootleg"]},
            headers=HEADERS,
        )
        assert refused.status_code == 422

    async def call() -> Any:
        async with Client(create_mcp_server(service)) as client:
            return await client.call_tool("library_missing_albums_report", arguments)

    result = asyncio.run(call())
    assert not result.is_error
    document = json.loads("".join(getattr(item, "text", "") for item in result.content))
    assert document["albums"] == direct["albums"]

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: service.paths))
    target = tmp_path / "Exports" / "missing.csv"
    target.parent.mkdir()
    command = [
        "automation",
        "call",
        OPERATION,
        "--input",
        json.dumps({**arguments, "csv_output": True}),
    ]
    assert main([*command, "--csv-output", str(target)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["albums"] == direct["albums"]
    # UTF-8 with a byte-order mark, as the Library export, for spreadsheets.
    assert target.read_bytes() == direct["csv"].encode("utf-8-sig")
    assert not target.with_name("missing.csv.partial").exists()
    # A result without a CSV writes nothing.
    other = tmp_path / "Exports" / "none.csv"
    plain = ["automation", "call", OPERATION, "--input", json.dumps(arguments)]
    assert main([*plain, "--csv-output", str(other)]) == 2
    assert not other.exists()
    assert cache.entries  # the pages were kept in the provider cache

    effects = capability_effects()
    assert effects[OPERATION] == "read-only"
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    assert capabilities[OPERATION]["uses_network"] is True
    for word in ("missing_albums_types", "missing_albums_official_only", "release_group", "csv"):
        assert word in capabilities[OPERATION]["summary"]
    spec = RUN_SPECS[OPERATION]
    assert (spec.hooks, spec.stop, spec.resume_after_stop) == ("items", "between_items", True)


def test_the_operation_run_stops_between_pages(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _files = library
    _sources(monkeypatch, FakeMusicBrainz())

    class Controls:
        def hooks(self, kind: str) -> dict[str, Any]:
            assert kind == "items"
            return {"is_cancelled": lambda: True, "progress": lambda *_args: None}

    stopped = service.invoke(
        OPERATION,
        {"artist": ARTIST, "artist_id": ARTIST_ID, "csv_output": True},
        controls=Controls(),
    )
    assert stopped["status"] == "stopped" and stopped["next_offset"] == 0
    assert "csv" not in stopped


def test_the_settings_travel_in_profiles_and_older_profiles_open(tmp_path: Path) -> None:
    defaults = UserSettings()
    assert defaults.missing_albums_types == "albums_and_eps"
    assert defaults.missing_albums_official_only is True
    assert defaults.missing_albums_title_match is True
    service = SettingsProfileService()
    chosen = UserSettings(
        missing_albums_types="all",
        missing_albums_official_only=False,
        missing_albums_title_match=False,
    )
    document = service.portable_document(chosen)
    for field in V0861_MISSING_ALBUMS_PROFILE_FIELDS:
        assert field in document["settings"]
    imported = service.preview_document(document, defaults).settings
    assert (imported.missing_albums_types, imported.missing_albums_official_only) == ("all", False)
    assert imported.missing_albums_title_match is False

    # A profile written before 0.8.61 has none of them: the receiving values stay.
    from beatneat.application import settings_profile

    older = service.portable_document(chosen)
    older["schema"] = "mp3-cleaner-settings-profile-v100"
    for field in (
        settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        older["settings"].pop(field, None)
    older["preserved_on_import"] = sorted(
        set(older["preserved_on_import"]) - settings_profile.MOOD_REVIEW_MACHINE_LOCAL_FIELDS
    )
    kept = service.preview_document(older, chosen).settings
    assert kept.missing_albums_types == "all" and kept.missing_albums_title_match is False


def _add_album(
    service: AutomationService, root: Path, title: str, tracks: int, *, year: int = 2001
) -> None:
    seed_tracks(
        service.session_factory,
        root,
        tuple(
            SeedTrack(title, ARTIST, f"{title} {n}", artist=ARTIST, track=n, year=year)
            for n in range(1, tracks + 1)
        ),
        files=[root / title / f"{n:02d}.mp3" for n in range(1, tracks + 1)],
    )


def test_a_held_single_leaves_the_album_of_its_title_missing(
    library: tuple[AutomationService, list[Path]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service, _files = library
    album = _group(50, "Thriller", "Album", date="1982-11-30")
    single = _group(51, "Thriller", "Single", date="1983-11-01")
    _add_album(service, tmp_path / "Library", "Thriller", 2, year=1983)
    _sources(monkeypatch, FakeMusicBrainz([album, single]))

    # The default types leave the single out, but it still takes the title match.
    default = service.invoke(OPERATION, {"artist": ARTIST, "artist_id": ARTIST_ID})
    assert [(row["title"], row["release_type"]) for row in default["albums"]] == [
        ("Thriller", "album")
    ]
    assert default["albums"][0]["same_title_albums"] == ["Thriller"]
    every = service.invoke(
        OPERATION,
        {
            "artist": ARTIST,
            "artist_id": ARTIST_ID,
            "types": ["album", "single"],
            "include_owned": True,
        },
    )
    by_type = {row["release_type"]: row for row in every["albums"]}
    assert (by_type["single"]["in_library"], by_type["single"]["matched_by"]) == (True, "title")
    assert by_type["album"]["in_library"] is False
    assert every["counts"]["in_library_by_title"] == 1


def test_two_compilations_of_one_title_count_once_by_the_nearest_year(
    library: tuple[AutomationService, list[Path]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service, _files = library
    older = _group(60, "Greatest Hits", "Album", "Compilation", date="1995-05-01")
    newer = _group(61, "Greatest Hits", "Album", "Compilation", date="2004-03-01")
    _add_album(service, tmp_path / "Library", "Greatest Hits", 8, year=2004)
    _sources(monkeypatch, FakeMusicBrainz([older, newer]))
    result = service.invoke(
        OPERATION,
        {"artist": ARTIST, "artist_id": ARTIST_ID, "types": ["compilation"], "include_owned": True},
    )
    by_date = {row["first_release_date"]: row for row in result["albums"]}
    assert by_date["2004-03-01"]["matched_by"] == "title"
    assert by_date["1995-05-01"]["in_library"] is False
    assert by_date["1995-05-01"]["same_title_albums"] == ["Greatest Hits"]


def test_an_outage_stops_the_run_with_what_it_read_and_continue_completes(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _files = library
    fillers = [_group(300 + n, f"Single {n:03d}", "Single", date="2000") for n in range(140)]
    client = FakeMusicBrainz([*OFFICIAL, *fillers])
    _sources(monkeypatch, client)
    base = {"artist": ARTIST, "artist_id": ARTIST_ID, "types": ["single"], "csv_output": True}

    client.fail_at = 100
    down = service.invoke(OPERATION, base)
    assert down["status"] == "stopped" and down["next_offset"] == 100
    assert down["stop_reason"] == "MusicBrainz did not answer; Continue tries again."
    assert "circuit_breaker" not in down["stop_reason"] and "csv" not in down
    assert len(down["albums"]) == 91

    client.fail_at = None
    client.broken_at = 100
    broken = service.invoke(OPERATION, base)
    assert broken["status"] == "stopped" and broken["next_offset"] == 100
    assert "could not be read" in broken["stop_reason"]

    client.broken_at = None
    client.empty_at = 100
    empty = service.invoke(OPERATION, base)
    assert empty["status"] == "stopped" and "empty page" in empty["stop_reason"]

    client.empty_at = None
    requests = len(client.requests)
    whole = service.invoke(OPERATION, base)
    assert whole["status"] == "complete" and whole["stop_reason"] is None
    assert len(whole["albums"]) == 141 and "csv" in whole
    assert len(client.requests) == requests + 1  # page 1 from the cache, page 2 read now


def test_a_capped_run_says_its_csv_is_partial_and_offsets_stop_below_the_cap(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _files = library
    singles = [_group(10_000 + n, f"S{n:05d}", "Single", date="2001") for n in range(5_000)]
    client = FakeMusicBrainz(singles)
    client.count = 5_400
    _sources(monkeypatch, client)
    base = {"artist": ARTIST, "artist_id": ARTIST_ID, "types": ["single"], "csv_output": True}
    capped = service.invoke(OPERATION, base)
    assert capped["status"] == "complete" and capped["limited"] is True
    assert len(client.requests) == 50  # never a page past the cap
    assert "first 5,000 of 5,400" in capped["csv_note"] and "csv" in capped
    for offset in (5_000, 9_900):
        with pytest.raises(ValueError, match="below 5,000"):
            service.invoke(OPERATION, {**base, "offset": offset})


def test_various_artists_is_refused(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _files = library
    client = FakeMusicBrainz()
    _sources(monkeypatch, client)
    for name in ("Various Artists", "various  artists", "VA"):
        with pytest.raises(ValueError, match="not one artist"):
            service.invoke(OPERATION, {"artist": name, "artist_id": ARTIST_ID})
    assert client.requests == []


def test_a_read_only_database_keeps_the_pages_in_memory(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    class ReadOnly(MemoryCache):
        def upsert(self, **_values: Any) -> None:
            raise OperationalError("INSERT", {}, Exception("attempt to write a readonly database"))

    service, _files = library
    client = FakeMusicBrainz()
    _sources(monkeypatch, client, cache=BestEffortCache(ReadOnly()))  # type: ignore[arg-type]
    base = {"artist": ARTIST, "artist_id": ARTIST_ID}
    first = service.invoke(OPERATION, base)
    again = service.invoke(OPERATION, {**base, "types": ["single"]})
    assert first["status"] == again["status"] == "complete"
    assert len(client.requests) == 1  # the second run's page came from memory


def test_the_gateway_follows_the_settings_without_a_request(tmp_path: Path) -> None:
    from beatneat.application.provider_runtime import create_musicbrainz_discography_gateway
    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "gateway.sqlite3"))
    offline = UserSettings(online_lookup_enabled=False)
    assert create_musicbrainz_discography_gateway(factory, offline) is None
    no_musicbrainz = UserSettings(online_lookup_enabled=True, musicbrainz_enabled=False)
    assert create_musicbrainz_discography_gateway(factory, no_musicbrainz) is None
    public = create_musicbrainz_discography_gateway(
        factory, UserSettings(online_lookup_enabled=True)
    )
    assert public._base == "https://musicbrainz.org/ws/2"
    assert public._http_client.requests_per_second <= 1.0
    assert isinstance(public._cache, BestEffortCache)
    mirror = create_musicbrainz_discography_gateway(
        factory,
        UserSettings(online_lookup_enabled=True, musicbrainz_mirror_url="http://localhost:5000"),
    )
    assert mirror._base == "http://localhost:5000/ws/2"


def test_the_artist_comes_from_the_research_of_the_matched_files(tmp_path: Path) -> None:
    from sqlalchemy import text

    from beatneat.application.missing_albums import read_artist_library, resolve_artist
    from beatneat.application.uat_seed import seed_synthetic_uat

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-missing-albums")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            record = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert record is not None and candidate is not None
            record.artist = record.album_artist = ARTIST
            record.album = "Glasshouse"
            record.current_identification_run_id = candidate.identification_run_id
            candidate.inventory_record_id = record.id
            candidate.provider = "acoustid+musicbrainz"
            candidate.provider_recording_id = "recording-1"
            candidate.status = "proposed"
            payload = {
                "artist_identities": [
                    {"artist_id": ARTIST_ID, "credited_name": ARTIST, "canonical_name": ARTIST}
                ]
            }
            session.execute(
                text(
                    "INSERT INTO provider_results (id, identification_run_id, provider, "
                    "result_kind, external_id, payload, from_cache, retrieved_at) VALUES "
                    "(:id, :run, 'musicbrainz', 'recording', 'recording-1', :payload, 0, :at)"
                ),
                {
                    "id": str(UUID(int=0x77)),
                    "run": candidate.identification_run_id,
                    "payload": json.dumps(payload),
                    "at": "2026-11-27 00:00:00.000000",
                },
            )
        artist_library = read_artist_library(service.session_factory, ARTIST)
        identity = resolve_artist(
            service.session_factory, artist_library, artist_id=None, search=None
        )
    finally:
        service.close()
    assert (identity.musicbrainz_id, identity.name, identity.found_by) == (
        ARTIST_ID,
        ARTIST,
        "library",
    )
