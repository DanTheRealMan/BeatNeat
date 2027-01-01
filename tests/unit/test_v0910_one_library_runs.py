"""0.9.10: a run or a plan for the whole library, a vote of its songs and a group of an album take
your library's songs and no others.

The same two songs lie in the library and in every place that is not in it: outside the saved
folders, in a folder whose name only begins like a saved one, below a folder that is saved without
its subfolders, in a hidden folder, as hidden files, and as records of files that are gone.
"""

from __future__ import annotations

import os
import posixpath
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, Final

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from tests.unit.application.library_statistics_support import (
    Track,
    add_fingerprint,
    add_root,
    seed_tracks,
)

from beatneat.application import (
    genre_reading,
    genre_repair,
    provider_runtime,
    title_repeats,
    track_totals_audit,
)
from beatneat.application.album_artwork_cohort import AlbumArtworkCohortService
from beatneat.application.album_review import inspect_album
from beatneat.application.album_spelling import LibraryAlbumSpellings
from beatneat.application.artist_names import read_library_spellings
from beatneat.application.cohort_service import CollectionCohortService
from beatneat.application.credit_spelling import LibraryArtistSpellings
from beatneat.application.genre_policy import cached_genre_counts, genre_policy
from beatneat.application.plex_artist_audit import read_inventory_index
from beatneat.application.plex_playlist_selection import select_playlist_tracks
from beatneat.application.review_spellings import review_spelling_sources
from beatneat.automation.audio_leveling_operations import AudioLevelingOperations, LevelingScope
from beatneat.automation.audio_quality_runs import AudioQualityRuns
from beatneat.automation.fingerprint_runs import MissingFingerprints
from beatneat.automation.format_conversion_operations import (
    ConversionScope,
    FormatConversionOperations,
)
from beatneat.automation.genre_repair_operations import GenreRepairOperations
from beatneat.automation.joint_credit_ids import JointCreditIdsOperations
from beatneat.automation.mood_batch import MoodBatchOperations
from beatneat.automation.plugin_runs import PluginRunOperations, PluginRunScope
from beatneat.automation.research_completion import deferred_research_audit
from beatneat.automation.service import (
    PROVIDER_MATCHES_CURRENT_TAGS_REASON,
    AutomationService,
)
from beatneat.automation.sound_operations import SoundRequest, SoundWorkshop
from beatneat.automation.tempo_key_batch import TempoKeyBatchOperations, TempoKeyScope
from beatneat.config import AppPaths
from beatneat.db import inventory_scope, left_out_files
from beatneat.db.inventory_scope import library_files, library_filter
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderLookupJobModel,
)
from beatneat.db.new_song_repository import NewSongStore
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.genre_policy import GenrePolicy
from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput, PlaylistRule
from beatneat.domain.sound_chain import SoundChain

NOW: Final = datetime(2026, 11, 2, 12, tzinfo=UTC)
MINE: Final = {"Music/A/1.mp3", "Music/A/2.mp3"}


def _songs(folder: str = "A/", **changed: Any) -> list[Track]:
    values = {"artist": "Beat Band", "album": "Record", "year": 1994, "genre": "BadMusic"}
    return [Track(f"{folder}{name}.mp3", **{**values, **changed}) for name in (1, 2)]


def _place(service: AutomationService, base: Path) -> None:
    """The library's two songs, and the same two in every place that is no part of it."""

    engine = service.engine
    add_root(engine, base / "Music")
    add_root(engine, base / "Single", recursive=False)
    seed_tracks(engine, base / "Music", _songs())
    strange: dict[str, Any] = {"artist": "BEAT BAND", "year": 1953}
    for folder in ("Outside", "Music 2", "Single/below", "Music/.staging"):
        seed_tracks(engine, base / folder, _songs(**strange))
    seed_tracks(engine, base / "Music", _songs("A/.", **strange))
    for folder in ("gone/", "A/old "):
        seed_tracks(engine, base / "Music", _songs(folder, status="unavailable", **strange))
    seed_tracks(engine, base / "Music", _songs("lost/", status="missing", **strange))
    prints = add_fingerprint(engine, "1" * 64), add_fingerprint(engine, "2" * 64)
    with service.session_factory.begin() as session:
        for record in session.query(InventoryRecordModel):
            first = record.filename.endswith("1.mp3")
            if record.status == "unavailable":
                record.error_message = "BeatNeat removed the file"
            record.title, record.album_artist = "Encore", "Ann North & Bob West"
            record.track_number, record.track_total, record.disc_number = 9, 9, 1
            record.identification_state = "identified"
            record.unresolved_reason = PROVIDER_MATCHES_CURRENT_TAGS_REASON
            # The first has a fingerprint and waits for a source; the second has none yet.
            record.fingerprint_state = "ready" if first else "not_started"
            record.current_fingerprint_id = prints[0] if first else None
            run = IdentificationRunModel(
                id=f"run-{record.id}",
                inventory_record_id=record.id,
                fingerprint_id=prints[1],
                source_size_bytes=1,
                source_modified_time_ns=1,
                resolver_version="9",
                scoring_policy_version="1",
                status="completed",
                created_at=NOW,
            )
            candidate = IdentificationCandidateModel(
                id=f"candidate-{record.id}",
                inventory_record_id=record.id,
                provider="musicbrainz",
                title="Encore",
                artist="Ann North & Bob West",
                album="Record",
                release_track_total=2,
                release_disc_number=1,
                status="applied",
                confidence_score=0.9,
                rank=1,
                query_summary="",
                retrieved_at=NOW,
            )
            session.add_all((run, candidate))
        session.add(
            ProviderLookupJobModel(
                id="job",
                fingerprint_id=prints[0],
                provider="musicbrainz",
                lookup_kind="recording",
                lookup_key="1",
                request_summary="",
                status="failed_retryable",
                attempt_count=1,
                next_attempt_at=NOW - timedelta(days=1),
                created_at=NOW,
                updated_at=NOW,
            )
        )


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AutomationService]:
    # A provider that an earlier test left paused would hold its due songs back.
    monkeypatch.setattr(provider_runtime, "_SHARED_CIRCUIT_BREAKERS", {})
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    _place(opened, tmp_path)
    yield opened
    opened.close()


def _names(paths: Iterable[object], base: Path) -> set[str]:
    return {Path(str(path)).relative_to(base).as_posix() for path in paths}


def _policy(service: AutomationService, session: Session) -> GenrePolicy:
    return genre_policy(session, service._settings())


def _paths_of(service: AutomationService, ids: Any) -> list[str]:
    record = InventoryRecordModel
    with service.session_factory() as session:
        return list(session.scalars(select(record.path).where(record.id.in_(ids))))


def _converted(service: AutomationService) -> list[Path]:
    operations = FormatConversionOperations(service)
    request: Any = SimpleNamespace(
        scope=ConversionScope(library=True, suffixes=["mp3"]), legacy_wav_shn=False
    )
    found = [item.path for item in operations._candidates(request, service._settings())]
    counted = operations._inventory_counts(request, service._settings())
    assert counted == {".mp3": len(found)}
    return found


def _sounded(service: AutomationService) -> list[Path]:
    """0.9.11: the Sound workshop counts by the names alone, and lists the same songs."""

    request = SoundRequest(scope=ConversionScope(library=True), chain=SoundChain())
    found = SoundWorkshop(service)._candidates(request, service._settings(), None, every=False)
    assert (found.count, found.kinds) == (len(found.listed), {".mp3": len(found.listed)})
    return [song.path for song in found.listed]


def _new_for_a_recipe(service: AutomationService) -> list[Path]:
    fresh = NewSongStore(service.session_factory).fresh(datetime(2000, 1, 1, tzinfo=UTC), 100)
    return [song.path for songs in fresh for song in songs]


def _leveled(service: AutomationService) -> list[str]:
    query = AudioLevelingOperations(service)._scope(
        LevelingScope(library=True), service._settings()
    )
    with service.session_factory() as session:
        return [record.path for record in session.scalars(query)]


def _measured(kind: type[TempoKeyBatchOperations]) -> Callable[[AutomationService], list[str]]:
    def chosen(service: AutomationService) -> list[str]:
        operations, scope = kind(service), TempoKeyScope(library=True)
        return _paths_of(service, operations._query(scope, operations._roots(service._settings())))

    return chosen


def _genres_repaired(service: AutomationService) -> list[str]:
    settings = service._settings()
    with service.session_factory() as session:
        targets = genre_repair.select_targets(session, _policy(service, session), settings)
    return [target.path for target in targets]


def _due_retries(service: AutomationService) -> list[str]:
    plan = service._plan_due_provider_retries()
    summary = service._provider_retry_followup_summary()
    assert summary["queued_path_count"] == summary["due_path_count"] == plan["path_count"]
    assert service.provider_retry_status()["path_count"] == plan["path_count"]
    return list(plan["selected_paths"])


def _pending(service: AutomationService) -> tuple[Path, ...]:
    with service.session_factory() as session:
        return InventoryRepository(session).list_pending_fingerprint_paths()


def _first(session: Session) -> Path:
    record = InventoryRecordModel
    return Path(session.scalars(select(record.path).where(record.id == 1)).one())


def _album(service: AutomationService) -> list[Path]:
    with service.session_factory() as session:
        return [Path(song.path) for song in inspect_album(session, _first(session)).tracks]


def _misfiled(service: AutomationService) -> list[Path]:
    seen: list[Path] = []

    def records(paths: Any, **_options: Any) -> list[Any]:
        seen.extend(paths)
        return []

    without_plex: Any = SimpleNamespace(
        session_factory=service.session_factory, _inventory_records=records
    )
    AutomationService.list_plex_misfiled(without_plex)
    return seen


def _playlist(service: AutomationService) -> list[str]:
    recipe = PlaylistRecipeInput(name="Made up", rule=PlaylistRule(decade=1990))
    old = PlaylistRecipeInput(name="Made up", rule=PlaylistRule(decade=1950))
    with service.session_factory() as session:
        base = _first(session).parents[2]
        found = select_playlist_tracks(session, recipe, base).tracks
        found += select_playlist_tracks(session, old, base).tracks
    return [track.path for track in found]


FIRST, SECOND = {"Music/A/1.mp3"}, {"Music/A/2.mp3"}
# What each run or plan takes when it is asked for the whole library.
RUNS: Final[dict[str, tuple[Callable[[AutomationService], Iterable[object]], set[str]]]] = {
    "conversion": (_converted, MINE),
    "leveling": (_leveled, MINE),
    "tempo and key": (_measured(TempoKeyBatchOperations), MINE),
    "the Sound workshop": (_sounded, MINE),
    # The second song is still preparing its fingerprint. Recipes wait for finished tags.
    # Both have a standing Apply, even if the second fingerprint is not ready.
    "a recipe for new songs": (_new_for_a_recipe, MINE),
    "mood": (_measured(MoodBatchOperations), MINE),
    "plugin": (lambda s: PluginRunOperations(s)._scope_paths(PluginRunScope(library=True)), MINE),
    "fingerprints": (lambda s: MissingFingerprints(s).run(count_only=True)["sample"], SECOND),
    "audio quality": (
        lambda s: AudioQualityRuns(s)._inventory(paths=None, roots=None, names=[], prefixes=[])[0],
        MINE,
    ),
    "genres repaired": (_genres_repaired, MINE),
    "titles numbered": (
        lambda s: [
            item["path"] for item in title_repeats.audit(s.session_factory)["tranche_items"]
        ],
        SECOND,
    ),
    "track totals": (
        lambda s: [item.path for item in track_totals_audit.audit_track_totals(s.session_factory)],
        MINE,
    ),
    "joint credits": (
        lambda s: [path for _id, path, _name in JointCreditIdsOperations(s)._candidates(None)],
        MINE,
    ),
    "lookups again": (_due_retries, FIRST),
    "the desktop's fingerprints": (_pending, SECOND),
    "Deep Research again": (
        lambda s: [item["path"] for item in deferred_research_audit(s.session_factory)["items"]],
        SECOND,
    ),
    "Plex artists": (
        lambda s: [
            track.path for track in read_inventory_index(s.session_factory).by_path.values()
        ],
        MINE,
    ),
    "Plex, misfiled": (_misfiled, MINE),
    "a playlist's rule": (_playlist, MINE),
    "albums inferred": (
        lambda s: [
            track.path
            for cohort in CollectionCohortService(s.session_factory).infer()
            for track in cohort.members
        ],
        MINE,
    ),
    "an album in Review": (_album, MINE),
}


@pytest.mark.parametrize("name", RUNS)
def test_a_run_for_the_whole_library_takes_only_its_songs(
    service: AutomationService, tmp_path: Path, name: str
) -> None:
    run, expected = RUNS[name]
    assert _names(run(service), tmp_path) == expected


def test_a_song_that_was_picked_may_come_from_elsewhere(
    service: AutomationService, tmp_path: Path
) -> None:
    below = tmp_path / "Single/below/A/1.mp3"
    settings = service._settings()
    leveling = AudioLevelingOperations(service)._scope(LevelingScope(paths=[below]), settings)
    tempo = TempoKeyBatchOperations(service)
    measured = tempo._query(TempoKeyScope(paths=[below]), tempo._roots(settings))
    with service.session_factory() as session:
        assert [record.path for record in session.scalars(leveling)] == [str(below)]
        picked = genre_repair.select_targets(
            session, _policy(service, session), settings, paths=[str(below)]
        )
        waiting = InventoryRepository(session).list_pending_fingerprint_paths(
            files=[tmp_path / "Outside/A/2.mp3"]
        )
    assert _paths_of(service, measured) == [str(below)]
    assert [target.path for target in picked] == [str(below)]
    assert _names(waiting, tmp_path) == {"Music/A/2.mp3", "Outside/A/2.mp3"}
    # A folder that is named is read as it is.
    named = MissingFingerprints(service).run(count_only=True, roots=[tmp_path / "Outside"])
    assert _names(named["sample"], tmp_path) == {"Outside/A/2.mp3"}


def test_a_folder_without_its_subfolders_is_converted_alone(
    service: AutomationService, tmp_path: Path
) -> None:
    """WAV files are also looked for in the folders: a scan did not list them once."""

    for name in ("Music/A/3.wav", "Music/.staging/3.wav", "Single/4.wav", "Single/below/5.wav"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"made up")
    operations = FormatConversionOperations(service)
    request: Any = SimpleNamespace(scope=ConversionScope(library=True), legacy_wav_shn=True)
    found = [item.path for item in operations._candidates(request, service._settings())]
    assert _names(found, tmp_path) == {"Music/A/3.wav", "Single/4.wav"}


def test_the_intake_folders_are_prepared_but_not_changed(
    service: AutomationService, tmp_path: Path
) -> None:
    _save(service, intake_folders=[str(tmp_path / "Outside")])
    assert _names(_pending(service), tmp_path) == {"Music/A/2.mp3", "Outside/A/2.mp3"}
    assert _names(_due_retries(service), tmp_path) == {"Music/A/1.mp3", "Outside/A/1.mp3"}
    for name in ("conversion", "genres repaired", "titles numbered"):
        run, expected = RUNS[name]
        assert _names(run(service), tmp_path) == expected, name


def _save(service: AutomationService, **changed: Any) -> None:
    with service.session_factory.begin() as session:
        settings = UserSettingsRepository(session)
        settings.save(settings.load().model_copy(update=changed))


def test_genres_are_read_again_for_the_library(service: AutomationService) -> None:
    factory = service.session_factory
    with factory() as session:
        assert genre_reading.missing_count(session) == 2
        assert genre_repair.unread_files(session) == 0
        session.execute(text("UPDATE inventory_records SET status = 'error' WHERE status = 'ok'"))
        assert genre_repair.unread_files(session) == 2
        session.rollback()
    assert genre_reading.read_genres(factory)["selected"] == 2


# -- votes -----------------------------------------------------------------------------------------


def test_only_your_songs_vote_on_a_spelling(service: AutomationService) -> None:
    factory, key = service.session_factory, artist_spelling_key("Beat Band")
    mine = Counter({"Beat Band": 2})
    assert read_library_spellings(factory, intake_folders=[]).counts["artist"] == mine
    assert LibraryArtistSpellings.read(factory).artists[key] == mine
    assert list(LibraryAlbumSpellings.read(factory).by_key.values()) == [
        Counter({("Record", "Ann North & Bob West"): 2})
    ]
    with factory() as session:
        assert InventoryRepository(session).count_artist_spellings("Beat Band") == {"Beat Band": 2}
        # Review looks a name up in an index, or counts all names at once.
        for indexed in (True, False):
            artists, albums = review_spelling_sources(session, indexed=indexed)
            assert artists.get().artists[key] == mine
            assert sum(albums.get().by_key["record"].values()) == 2
        policy = _policy(service, session)
        session.execute(text("UPDATE inventory_records SET genre = 'Rock'"))
        votes_for = genre_repair.artist_genre_counts(session, policy)
        assert votes_for == {"beat band": {"rock": 2}}


def test_a_folder_that_was_taken_off_loses_its_genre_votes_at_once(
    service: AutomationService, tmp_path: Path
) -> None:
    factory = service.session_factory
    with factory.begin() as session:
        session.execute(text("UPDATE inventory_records SET genre = 'Folk'"))
    with factory() as session:
        assert cached_genre_counts(session, frozenset()) == {"Folk": 2}
    with factory.begin() as session:
        RootRepository(session).delete_root(tmp_path / "Music")
    with factory() as session:
        assert cached_genre_counts(session, frozenset()) == {}


# -- covers ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("picked", ["Music/A/1.mp3", "Outside/A/1.mp3"])
def test_a_cover_is_shared_with_songs_of_the_library(
    service: AutomationService, tmp_path: Path, picked: str
) -> None:
    """A song from elsewhere, an intake folder for example, shares it with its own folder too."""

    rows = [
        SimpleNamespace(
            inventory_record_id=record_id,
            path=path,
            proposed_album="Other",
            researched_artist=None,
            proposed_artist="Ann",
        )
        for record_id, path in _all(service)
    ]
    cohorts = AlbumArtworkCohortService(service.session_factory)
    tagged = cohorts.resolve(
        tmp_path / picked, album=None, artist=None, include_review_proposals=False
    )
    proposed = cohorts.resolve(tmp_path / picked, album="Other", artist="Ann", review_rows=rows)  # type: ignore[arg-type]
    for cohort in (tagged, proposed):
        names = _names(cohort.paths, tmp_path)
        if picked.startswith("Music"):
            assert names == MINE
        else:
            assert names == MINE | {"Outside/A/1.mp3", "Outside/A/2.mp3"}


def _all(service: AutomationService) -> list[tuple[int, str]]:
    record = InventoryRecordModel
    with service.session_factory() as session:
        return [(key, path) for key, path in session.execute(select(record.id, record.path))]


# -- what is in the library ------------------------------------------------------------------------


def _library(service: AutomationService, base: Path) -> set[str]:
    with service.session_factory() as session:
        chosen = select(InventoryRecordModel.id).where(*library_files(session))
        return _names(_paths_of(service, set(session.scalars(chosen))), base)


def test_songs_in_hidden_folders_are_in_the_library_when_they_are_scanned(
    service: AutomationService, tmp_path: Path
) -> None:
    hidden = {"Music/.staging/A/1.mp3", "Music/.staging/A/2.mp3"}
    assert _library(service, tmp_path) == MINE
    _save(service, scan_hidden_folders=True)
    assert _library(service, tmp_path) == MINE | hidden
    _save(service, scan_hidden_folders=False)
    # A folder that was chosen itself is the library, whatever its name.
    add_root(service.engine, tmp_path / "Music/.staging")
    assert _library(service, tmp_path) == MINE | hidden


def test_letter_case_makes_two_folders_where_the_system_says_so(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    linux = SimpleNamespace(path=posixpath, sep="/", fspath=os.fspath)
    monkeypatch.setattr(inventory_scope, "os", linux)
    monkeypatch.setattr(inventory_scope, "Path", PurePosixPath)
    with service.session_factory.begin() as session:
        session.execute(text("DELETE FROM scan_roots"))
        session.execute(
            text(
                "INSERT INTO scan_roots (path, normalized_path, recursive, available) "
                "VALUES ('/Music', '/Music', 1, 1)"
            )
        )
        for key, path in ((1, "/Music/1.mp3"), (2, "/music/2.mp3")):
            session.execute(
                text("UPDATE inventory_records SET normalized_path = :path WHERE id = :key"),
                {"path": path, "key": key},
            )
    record = InventoryRecordModel
    with service.session_factory() as session:
        for scope in (library_files(session), left_out_files.left_out_scope(session)):
            assert list(session.scalars(select(record.id).where(*scope))) == [1]


def test_a_missing_song_is_counted_once(service: AutomationService) -> None:
    """Older versions marked a song "missing": it is out of reach, and no more in the library."""

    with service.session_factory() as session:
        assert left_out_files.left_out_files(session).unreachable == 2
        assert InventoryRepository(session).count(inventory_filter=library_filter(session)) == 2


def test_without_a_saved_folder_every_song_is_the_library(service: AutomationService) -> None:
    with service.session_factory.begin() as session:
        session.execute(text("DELETE FROM scan_roots"))
    # All but the hidden files, and those that are gone or missing.
    every = 2 * 5
    assert len(_genres_repaired(service)) == every
    scope = GenreRepairOperations(service)._genre_scope()
    with service.session_factory() as session:
        assert InventoryRepository(session).count(inventory_filter=scope) == every
