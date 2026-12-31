"""0.9.10: "your library" is one set of songs, whoever counts it.

Two ways to ask, and neither knows how a page reads its number:

* the same small library of odd files, asked in every place, against numbers written down here;
* the same library again with files that are not in it: hidden, in a hidden folder, outside the
  saved folders, in a folder whose name only begins like a saved one, below a folder that is saved
  without its subfolders, and records of files that are gone. No answer may change.

The second goes through every operation of the automation service that only reads, so a new count
is asked without a line here, and through the plans in ``PLANS``: what a run over the whole library
would take. When it fails, the new query spells its own scope: use ``library_files`` (or
``library_filter``) of ``db/inventory_scope``. ``test_v0910_one_library_runs`` names the songs that
each run, vote and group takes.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from tests.unit.application.library_statistics_support import (
    Track,
    add_fingerprint,
    add_root,
    seed_tracks,
)
from tests.unit.providers.test_v0910_polite_waits import FakeClock

from beatneat.application import provider_runtime
from beatneat.application.album_index import read_album_index
from beatneat.application.library_analytics import TAB_IDS
from beatneat.application.library_checkup import read_checkup_summary, run_checkup
from beatneat.application.library_statistics import compute_metrics
from beatneat.application.review_lists import read_kept_tracks, read_review_list_facts
from beatneat.application.tool_states import read_tool_states
from beatneat.application.unreadable_files import (
    FINGERPRINT_ENGINE_VERSION,
    health_fingerprint_failures,
)
from beatneat.automation.api import create_api_app
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths
from beatneat.db.home_overview_repository import HomeOverviewRepository
from beatneat.providers.http import RateLimiter

TOKEN: Final = "made-up-test"
BAD: Final = '[{"code":"frame_error","severity":"fail","message":"made up"}]'
# Another spelling in the tags, no other album: letter case, "ß" and a second space.
LIBRARY: Final = (
    Track("A/1.flac", "Straße", album="Bär", genre="Pop", artwork=1, year=1990, integrity="pass"),
    Track("A/2.mp3", "STRASSE", album="BÄR", genre="Unknown", artwork=2, year=1990),
    Track("A/3.mp3", "straße", album="bär"),
    Track("B/4.mp3", "Ann", album="Two  words", genre="Rock", artwork=1, integrity="fail"),
    # The scan could not read its tags: nobody knows whether it has a cover or a genre.
    Track("B/5.mp3", status="error", extra={"metadata_state": "failed", "title": None}),
    Track("B/6.mp3", "Ann", album="Two words", genre="Rock", artwork=1, review_state="rejected"),
)
SINGLE: Final = (
    Track("7.mp3", "ann", genre="Rock", artwork=1, fingerprint_state="failed", fingerprint=None),
)
TRACKS: Final = 7
ARTISTS: Final = 2
ALBUMS: Final = 2


def _facts(track: Track, **changed: Any) -> Track:
    values = {item.name: getattr(track, item.name) for item in fields(Track)}
    return Track(**{**values, **changed})


def _like(track: Track, folder: str = "", **changed: Any) -> Track:
    """A stranger that every count would take, were it in the library."""

    return _facts(track, relative=folder + track.relative.replace("/", "-"), **changed)


# One of every kind that some page counts.
_KINDS: Final = (
    *LIBRARY,
    *SINGLE,
    Track("8.wav", "Odd", album="Odd", genre="Odd", duration=100.0, bitrate=100, year=1950),
    Track("9.mp3", "Odd", album="Odd", identification_state="unresolved", integrity="fail"),
    Track("10.mp3", identification_state="blocked", extra={"title": None}),
    Track("11.mp3", identification_state="failed", review_state="required"),
    Track("12.mp3", status="missing", extra={"metadata_state": "not_started"}),
)


def _fill(engine: Engine, base: Path, *, strangers: bool) -> None:
    fingerprints = {"same": add_fingerprint(engine, "1" * 64)}
    music, single = base / "Music", base / "Single"
    add_root(engine, music)
    add_root(engine, single, recursive=False)
    seed_tracks(engine, music, LIBRARY)
    seed_tracks(engine, single, SINGLE)
    if strangers:
        twins = [
            _like(track, fingerprint="same", fingerprint_state="ready")
            for track in (LIBRARY[0], LIBRARY[1])
        ]
        for folder in (base / "Outside", base / "Music 2", single / "below"):
            seed_tracks(engine, folder, _KINDS)
            seed_tracks(engine, folder / "twins", twins, fingerprints=fingerprints)
        for root, folder in ((music, "A/."), (music, "A/.staging/"), (single, ".")):
            seed_tracks(engine, root, [_like(track, folder) for track in _KINDS])
        gone = [_like(track, "gone/", status="unavailable") for track in _KINDS]
        seed_tracks(engine, music, gone)
    with engine.begin() as connection:
        for statement in (
            "UPDATE inventory_records SET audio_integrity_findings = :bad "
            "WHERE audio_integrity_state = 'fail'",
            "UPDATE inventory_records SET fingerprint_failure_kind = 'drm_protected', "
            f"fingerprint_engine_version = {FINGERPRINT_ENGINE_VERSION} "
            "WHERE fingerprint_state = 'failed'",
            "UPDATE inventory_records SET error_message = 'Permission denied' "
            "WHERE status = 'error'",
            "UPDATE inventory_records SET error_message = 'BeatNeat removed the file' "
            "WHERE status = 'unavailable'",
        ):
            connection.execute(text(statement), {"bad": BAD} if ":bad" in statement else {})
        connection.execute(
            text(
                "INSERT INTO scan_jobs (id, scope_snapshot, status, files_seen, files_completed, "
                "error_count, created_at, updated_at, started_at, finished_at) VALUES (:id, '{}', "
                "'completed', 1, 1, 0, :at, :at, :at, :at)"
            ),
            {"id": "0" * 32, "at": "2026-11-01 13:00:00.000000"},
        )


@pytest.fixture
def opened(tmp_path: Path) -> Iterator[Any]:
    services = []

    def open_(name: str, *, strangers: bool) -> AutomationService:
        service = AutomationService.open(AppPaths.from_base(tmp_path / name))
        services.append(service)
        _fill(service.engine, tmp_path, strangers=strangers)
        return service

    yield open_
    for service in services:
        service.close()


@pytest.mark.allow_loopback
@pytest.mark.parametrize("strangers", [False, True], ids=["alone", "with strangers"])
def test_every_place_names_the_same_number(opened: Any, strangers: bool) -> None:
    service: AutomationService = opened("app", strangers=strangers)
    factory, invoke = service.session_factory, service.invoke
    with factory() as session:
        home = HomeOverviewRepository(session).library_status()
        statistics = compute_metrics(session, now=datetime(2026, 11, 2, tzinfo=UTC)).metrics
    index = read_album_index(factory)
    inventory = invoke("library.inventory.list", {"include_view_counts": True})
    pipeline = invoke("library.pipeline.summary", {})
    kpis = invoke("analytics.metrics", {"metrics": ["library_kpis"]})["metrics"][0]
    checked = {item["tool"]: item for item in run_checkup(factory)["items"]}
    tools = read_tool_states(factory)
    with TestClient(
        create_api_app(service, api_token=TOKEN), headers={"Authorization": f"Bearer {TOKEN}"}
    ) as client:
        web = client.get("/v1/library/inventory", params={"include_view_counts": True}).json()

    values = {row["key"]: row["values"][0] for row in kpis["rows"]}
    assert {
        "Home": (home.tracks, home.artists, home.albums, home.size_bytes),
        "Statistics": tuple(
            statistics[key] for key in ("tracks", "artists", "albums", "total_bytes")
        ),
        "Analytics": tuple(values[key] for key in ("tracks", "artists", "albums", "size")),
    } == dict.fromkeys(
        ("Home", "Statistics", "Analytics"), (TRACKS, ARTISTS, ALBUMS, TRACKS * 1_000_000)
    )
    albums = [album for album in index.albums if album.title]
    assert len(albums) == ALBUMS
    assert sum(album.tracks for album in albums) == TRACKS - 2  # 5 and 7 name no album.

    assert {
        "Library": inventory["total"],
        "HTTP": web["total"],
        "Library views": inventory["view_counts"]["all"],
        "Pipeline": pipeline["total"],
    } == dict.fromkeys(("Library", "HTTP", "Library views", "Pipeline"), TRACKS)
    # Two have a verdict on their audio.
    integrity = checked["integrity"]
    assert integrity["never"] + integrity["unread"] == TRACKS - 2

    # Without a genre: the junk one and the empty one. The unread file is not known to lack one.
    assert {
        "Library": invoke("library.inventory.list", {"need": "no_genre"})["total"],
        "Check-up": checked["genres"]["found"],
        "Statistics": statistics["genres"]["tracks_none"],
    } == {"Library": 2, "Check-up": 2, "Statistics": 2}
    assert {
        "Library": invoke("library.inventory.list", {"need": "no_cover"})["total"],
        "Library views": inventory["view_counts"]["no_cover"],
        "Tools": tools["cover_only"].missing_covers,
        "Statistics": statistics["covers"]["without_cover"],
    } == {"Library": 1, "Library views": 1, "Tools": 1, "Statistics": 1}
    assert statistics["covers"]["unread"] == statistics["genres"]["tracks_unread"] == 1

    damaged, unreadable = checked["integrity"]["found"], health_fingerprint_failures(factory)
    assert damaged == tools["integrity"].badge.count == 1
    assert unreadable.unreadable == 1
    with factory() as session:
        assert len(read_kept_tracks(session)) == read_review_list_facts(session).kept == 1
    for words in ("Straße", "strasse", "STRASSE", "STRAßE"):
        assert invoke("library.inventory.list", {"text": words})["total"] == 3, words


# -- every operation that only reads ---------------------------------------------------------------

# Why an answer may differ when only strangers are added.
MAY_DIFFER: Final = {
    "library.paths.check": "names the files that no write can reach, hidden ones among them",
    "library.coverage.audit": "compares the folders with every record, hidden ones among them",
    "maintenance.cache.status": "measures BeatNeat's own files",
    "maintenance.cache.preview_prune": "measures BeatNeat's own files",
    "maintenance.database.preview_prune": "measures the database with all its records",
    "maintenance.database.compress.preview": "measures the database with all its records",
    "maintenance.database.status": "measures the database with all its records",
}
# What a run over the whole library would take. These may write to the database, so the test asks
# them last, each library its own.
PLANS: Final[dict[str, dict[str, Any]]] = {
    "library.convert_formats.preview": {
        "request": {"scope": {"library": True, "suffixes": ["mp3"]}, "target": "opus"}
    },
    "library.fingerprint.missing": {"count_only": True},
    "library.audio_quality.missing": {"count_only": True, "scope": "library"},
    "library.genres.read": {"count_only": True},
    "library.lossy_origin.audit": {"count_only": True},
    "library.decode_verify.audit": {"count_only": True},
    "library.cover_facts.read": {"count_only": True},
    "library.integrity_recheck.run": {"count_only": True, "which": "all"},
    "library.statistics.snapshots.take": {},
    "library.checkup.run": {},
}
# What tells no number of the library: times, and marks that say whether something changed.
_NO_FACT: Final = (
    *("at", "local", "seconds", "milliseconds", "version", "revision", "performance", "id"),
    "database_bytes",
)


def _facts_of(answer: object, where: str = "") -> Iterator[tuple[str, object]]:
    if isinstance(answer, dict):
        for key, value in answer.items():
            if not any(key == word or key.endswith(f"_{word}") for word in _NO_FACT):
                yield from _facts_of(value, f"{where}.{key}")
    elif isinstance(answer, list):
        yield f"{where}[]", len(answer)
        for index, value in enumerate(answer):
            yield from _facts_of(value, f"{where}[{index}]")
    else:
        yield where, answer


def _answers(service: AutomationService, app: Path) -> dict[str, object]:
    answers: dict[str, object] = {}
    for capability in _CAPABILITIES:
        name = capability.name
        if (
            name in MAY_DIFFER
            or capability.confirmation != "none"
            or capability.mutates_media
            or capability.mutates_database
            or capability.uses_network
            or capability.controls_server
            or capability.changes_system
        ):
            continue
        try:
            answers[name] = service.invoke(name, {})
        except (ValueError, RuntimeError, OSError):
            continue  # It wants arguments, or folders that are there.
    for tab in TAB_IDS:
        answers[f"Analytics, {tab}"] = service.invoke("analytics.metrics", {"tab": tab})
    factory = service.session_factory
    with factory() as session:
        home = HomeOverviewRepository(session).library_status()
        kept = [track.path for track in read_kept_tracks(session)]
    health = health_fingerprint_failures(factory)
    answers["Home"] = [home.tracks, home.albums, home.artists, home.size_bytes]
    answers["Home, files to look at"] = {
        name: getattr(health, name)
        for name in ("outdated", "unreadable", "measurement_unreadable", "unread", "never")
    }
    answers["Kept in Review"] = kept
    answers["Check-up"] = run_checkup(factory)
    saved = read_checkup_summary(factory)
    answers["Check-up, saved"] = [saved.checks, saved.findings, saved.largest_count, saved.clear]
    answers["Tools"] = {
        key: [state.text, state.scope_tracks, state.missing_covers, state.unknown_covers]
        for key, state in read_tool_states(factory).items()
    }
    answers |= {f"Plan, {name}": service.invoke(name, asked) for name, asked in PLANS.items()}
    # Both libraries have the same folders; only BeatNeat's own folder differs.
    documents = json.dumps(answers, default=str)
    return dict(json.loads(documents.replace(json.dumps(str(app))[1:-1], "")))


def test_a_file_that_is_not_in_the_library_changes_no_answer(
    opened: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both libraries see the same provider cooldown, even if a previous test got a 503.
    # Its end time is computed from both clocks each time system.activity is read.
    limiter = RateLimiter(
        requests_per_second=1.0,
        clock=FakeClock(),
        wall_clock=lambda: datetime(2026, 11, 2, tzinfo=UTC),
    )
    limiter.record_service_unavailable()
    monkeypatch.setattr(provider_runtime, "_SHARED_LIMITERS", {("example", 1.0): limiter})
    alone = _answers(opened("app", strangers=False), tmp_path / "app")
    among = _answers(opened("more", strangers=True), tmp_path / "more")

    changed = {}
    for name, answer in alone.items():
        before, after = dict(_facts_of(answer)), dict(_facts_of(among.get(name)))
        differs = [key for key in {**before, **after} if before.get(key) != after.get(key)]
        if differs:
            changed[name] = [(key, before.get(key), after.get(key)) for key in differs[:4]]
    assert not changed, "\n".join(f"{name}: {what}" for name, what in changed.items())
    assert set(among) == set(alone)
    # The test asks something: these answers count the library.
    assert {"library.inventory.list", "analytics.metrics", "review.queue.page"} <= set(alone)
