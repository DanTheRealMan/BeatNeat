"""v0.7.2 research: tracklist absence, single titles, single-tracklist leads, outage waits."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.application.deep_research_service import DeepResearchService, TrackCue
from beatneat.application.release_policy import (
    ORIGINAL_TRACKLIST_PROVEN_MARKER,
    REISSUE_SERIES_EDITION_MARKER,
    SINGLE_TRACKLIST_LEAD_SOURCE,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.providers.http import ProviderHttpError
from beatneat.providers.musicbrainz import (
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 9, 26, tzinfo=UTC)
_LEAD = "50000000-0000-4000-8000-000000000001"
_GROUP = "60000000-0000-4000-8000-000000000001"


def _id(number: int) -> str:
    return f"50000000-0000-4000-8000-{number:012d}"


def _release(
    title: str,
    date: str,
    *,
    group_id: str,
    group_title: str | None = None,
    primary: str = "Album",
    secondary: tuple[str, ...] = (),
    artist: str = "Jack Greene",
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id=_id(abs(hash((title, date, group_id))) % 10**9),
        title=title,
        date=date,
        country="US",
        status="Official",
        release_group_id=group_id,
        release_group_title=group_title or title,
        release_group_first_release_date=date,
        secondary_types=secondary,
        primary_type=primary,
        artist_credit=artist,
    )


def _seed(factory: SessionFactory, path: Path, *, title: str, artist: str) -> int:
    with factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=1234, modified_time_ns=5678, status="ok"
        )
        fingerprint = IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=180.0,
            generated_at=_NOW,
        )
        model = session.get(InventoryRecordModel, inventory.id)
        assert model is not None
        model.title, model.artist, model.album = title, artist, "Golden Hits"
        model.album_artist, model.date, model.duration_seconds = "Various Artists", "1998", 180.0
        session.commit()
        return fingerprint.id


def _proposals(tmp_path: Path, provider: object, recording: MusicBrainzRecording, matches=(), **kw):
    tmp_path.mkdir(parents=True, exist_ok=True)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "01 Track.mp3"
    _seed(factory, path, title=recording.title, artist=recording.artist_credit)
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None
    hit = MusicBrainzSearchHit(
        recording.recording_id, recording.title, recording.artist_credit, 180000, 1.0, _NOW, False
    )
    return DeepResearchService(
        session_factory=factory, musicbrainz=provider, now=lambda: _NOW
    )._proposals(
        inventory,
        [
            (
                recording,
                TrackCue(recording.title, recording.artist_credit, "current tags"),
                hit,
                0.95,
            )
        ],
        tuple(matches),
        **kw,
    )


class _Tracklist:
    def __init__(self, titles: tuple[str, ...]) -> None:
        self.titles = titles

    def original_edition_track_titles(self, group_id: str, *, first_release_year: int, **_kw):
        return self.titles


def _store_album(title: str) -> WikidataOriginalAlbumMatch:
    return WikidataOriginalAlbumMatch(
        song_entity_id="itunes-track-1",
        title=title,
        artist="Jack Greene",
        album_entity_id="itunes-collection-1",
        album="There Goes My Everything",
        musicbrainz_release_group_id=_GROUP,
        retrieved_at=_NOW,
        from_cache=False,
        release_date="1966-01-01",
        provider_key="itunes",
        provider_name="Apple Music catalog",
        collection_verified=True,
        musicbrainz_classification_verified=True,
        musicbrainz_first_release_date="1966",
    )


def test_catalog_album_whose_original_tracklist_lacks_the_song_is_rejected(tmp_path: Path) -> None:
    """Jack Greene: Apple files the 1969 "Statue of a Fool" under a 1966 album title."""

    compilation = _release(
        "Classic Country", "1998", group_id=_id(90), secondary=("Compilation",), artist="VA"
    )
    recording = MusicBrainzRecording(
        _LEAD, "Statue of a Fool", "Jack Greene", 180000, (compilation,), _NOW, False
    )
    original = (
        "There Goes My Everything",
        "The Hurtin's All Over",
        "Ever Since My Baby Went Away",
        "Wanting You But Never Having You",
        "Just Between the Two of Us",
    )
    absent = _proposals(
        tmp_path / "a", _Tracklist(original), recording, (_store_album("Statue of a Fool"),)
    )
    assert not any(p.album == "There Goes My Everything" for p in absent)

    listed = _proposals(
        tmp_path / "b",
        _Tracklist((*original, "Statue of a Fool")),
        recording,
        (_store_album("Statue of a Fool"),),
    )
    album = [p for p in listed if p.album == "There Goes My Everything"]
    assert album and ORIGINAL_TRACKLIST_PROVEN_MARKER in album[0].query_summary

    # A short or missing tracklist proves nothing either way.
    unknown = _proposals(
        tmp_path / "c", _Tracklist(("A", "B")), recording, (_store_album("Statue of a Fool"),)
    )
    assert any(p.album == "There Goes My Everything" for p in unknown)


def test_single_titled_for_another_song_is_not_its_single(tmp_path: Path) -> None:
    """Billy Ocean: "Caribbean Queen" as a B-side of "When the Going Gets Tough"."""

    b_side = _release(
        "When the Going Gets Tough, the Tough Get Going",
        "1985",
        group_id=_id(71),
        primary="Single",
        artist="Billy Ocean",
    )
    recording = MusicBrainzRecording(
        _LEAD,
        "Caribbean Queen (No More Love on the Run)",
        "Billy Ocean",
        180000,
        (b_side,),
        _NOW,
        False,
    )
    assert not _proposals(tmp_path / "a", object(), recording, catalogs_consulted=True)

    own_single = _release(
        "Caribbean Queen (No More Love on the Run)",
        "1984",
        group_id=_id(72),
        primary="Single",
        artist="Billy Ocean",
    )
    recording = MusicBrainzRecording(
        _LEAD,
        "Caribbean Queen (No More Love on the Run)",
        "Billy Ocean",
        180000,
        (b_side, own_single),
        _NOW,
        False,
    )
    proposals = _proposals(tmp_path / "b", object(), recording, catalogs_consulted=True)
    assert [p.album for p in proposals] == ["Caribbean Queen (No More Love on the Run)"]


def test_reissue_series_edition_is_marked_for_review(tmp_path: Path) -> None:
    """Otis Spann: "Blues Masters, Volume 10" (1990 CD) in the "Portraits in Blues" group."""

    reissue = _release(
        "Blues Masters, Volume 10",
        "1990-11-30",
        group_id=_GROUP,
        group_title="Portraits in Blues",
        artist="Otis Spann",
    )
    recording = MusicBrainzRecording(
        _LEAD, "Keep Your Hands Out of My Pocket", "Otis Spann", 180000, (reissue,), _NOW, False
    )
    proposals = _proposals(tmp_path, object(), recording)
    assert proposals[0].album == "Portraits in Blues"
    assert REISSUE_SERIES_EDITION_MARKER in proposals[0].query_summary


def test_original_single_tracklist_names_the_recording_search_missed(tmp_path: Path) -> None:
    """The Four Aces: every search hit is a compilation copy; the 1953 single names its own."""

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "03 Stranger in Paradise.mp3"
    _seed(factory, path, title="Stranger in Paradise", artist="The Four Aces")
    compilation = _release(
        "100 Favorites", "2001", group_id=_id(91), secondary=("Compilation",), artist="VA"
    )
    single = _release(
        "Stranger in Paradise", "1953", group_id=_id(92), primary="Single", artist="The Four Aces"
    )

    class Provider:
        def __init__(self) -> None:
            self.single_searches: list[tuple[str, str]] = []

        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return tuple(
                MusicBrainzSearchHit(
                    _id(10 + index),
                    "Stranger in Paradise",
                    "The Four Aces",
                    180000,
                    1.0,
                    _NOW,
                    False,
                )
                for index in range(3)
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            releases = (single,) if recording_id == _LEAD else (compilation,)
            return MusicBrainzRecording(
                recording_id,
                "Stranger in Paradise",
                "The Four Aces",
                181000,
                releases,
                _NOW,
                False,
            )

        def search_single_release_group_ids(self, *, artist: str, title: str, **_kw):
            self.single_searches.append((artist, title))
            return (_id(92),)

        def earliest_edition_tracks(self, group_id: str, **_kw):
            assert group_id == _id(92)
            return 1953, (("Stranger in Paradise", _LEAD, 181000), ("B-Side", _id(99), 150000))

    provider = Provider()
    DeepResearchService(
        session_factory=factory, musicbrainz=provider, now=lambda: _NOW, maximum_candidates=3
    ).identify(path)

    assert provider.single_searches
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=20)
    lead = [c for c in candidates if c.provider_recording_id == _LEAD]
    assert lead and lead[0].album == "Stranger in Paradise"
    assert lead[0].original_release_date == "1953"
    assert SINGLE_TRACKLIST_LEAD_SOURCE in lead[0].query_summary


def test_wikidata_album_group_is_verified_by_its_own_original_tracklist() -> None:
    """The Young Rascals: a text search by "The Rascals" misses the album's credited group."""

    class Gateway:
        def original_edition_track_titles(self, group_id: str, *, first_release_year: int, **_kw):
            assert (group_id, first_release_year) == (_GROUP, 1967)
            return ("What Is the Reason", "Since I Fell for You", "Lonely Too Long", "More")

    service = DeepResearchService(
        session_factory=lambda: None,  # type: ignore[arg-type,return-value]
        musicbrainz=Gateway(),  # type: ignore[arg-type]
        now=lambda: _NOW,
    )
    match = WikidataOriginalAlbumMatch(
        song_entity_id="Q1",
        title="I've Been Lonely Too Long",
        artist="The Rascals",
        album_entity_id="Q2",
        album="Groovin",
        musicbrainz_release_group_id=_GROUP,
        retrieved_at=_NOW,
        from_cache=False,
        release_date="1967-01-09",
        provider_key="wikidata",
        performer_album_verified=True,
    )
    recording = MusicBrainzRecording(
        _LEAD, "Lonely Too Long", "The Rascals", 180000, (), _NOW, False
    )
    hit = MusicBrainzSearchHit(_LEAD, "Lonely Too Long", "The Rascals", 180000, 1.0, _NOW, False)
    cue = TrackCue("Lonely Too Long", "The Rascals", "current tags")
    [verified] = service._catalog_group_proven_by_tracklist([match], [(recording, cue, hit, 0.9)])
    assert verified.musicbrainz_classification_verified
    assert verified.musicbrainz_first_release_date == "1967-01-09"
    assert service._catalog_group_proven_by_tracklist([match], []) is None  # title alone differs


def test_outage_wait_follows_the_shared_breaker_cooldown() -> None:
    """v0.7.3: wait the breaker's actual remaining cooldown, not a fixed 50 s/100 s."""

    sleeps: list[float] = []
    remaining = [12.0]
    service = DeepResearchService(
        session_factory=lambda: None,  # type: ignore[arg-type,return-value]
        musicbrainz=object(),  # type: ignore[arg-type]
        now=lambda: _NOW,
        sleep=sleeps.append,
        provider_cooldown_remaining=lambda: remaining[0],
    )
    outage = ProviderHttpError(
        "cooldown", status=None, retryable=True, failure_kind="circuit_breaker"
    )
    calls: list[int] = []

    def flaky() -> str:
        calls.append(1)
        if len(calls) == 1:
            raise outage
        return "ok"

    assert service._musicbrainz_call(flaky) == "ok"
    assert sum(sleeps) == pytest.approx(13.0)  # 12 s left + 1 s margin

    sleeps.clear()
    remaining[0] = 0.0  # a direct 503 before the circuit opened: a short pause
    calls.clear()
    service._outage_waits_left = 3
    service._outage_seconds_left = 180.0
    assert service._musicbrainz_call(flaky) == "ok"
    assert sum(sleeps) == pytest.approx(2.0)


def test_musicbrainz_outage_is_waited_out_twice_then_reported() -> None:
    sleeps: list[float] = []
    service = DeepResearchService(
        session_factory=lambda: None,  # type: ignore[arg-type,return-value]
        musicbrainz=object(),  # type: ignore[arg-type]
        now=lambda: _NOW,
        sleep=sleeps.append,
    )
    outage = ProviderHttpError(
        "cooldown", status=None, retryable=True, failure_kind="circuit_breaker"
    )
    calls: list[int] = []

    def flaky(value: int) -> int:
        calls.append(value)
        if len(calls) < 3:
            raise outage
        return value * 2

    assert service._musicbrainz_call(flaky, 21) == 42
    assert sum(sleeps) == pytest.approx(150.0)  # 50 s then 100 s

    def down() -> None:
        raise outage

    with pytest.raises(ProviderHttpError):
        service._musicbrainz_call(down)  # the track's two waits are spent

    service._outage_waits_left = 2
    sleeps.clear()
    terminal = ProviderHttpError("gone", status=404, retryable=False)

    def missing() -> None:
        raise terminal

    with pytest.raises(ProviderHttpError):
        service._musicbrainz_call(missing)
    assert sleeps == []
