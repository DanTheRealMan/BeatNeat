"""v0.7.1 candidate finding: fingerprint leads, original tracklists, single-only originals."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from beatneat.application.deep_research_service import DeepResearchService, TrackCue
from beatneat.application.release_policy import (
    DEFAULT_ALBUM_CHOICE_POLICY,
    EDITION_ONLY_RELEASE_MARKER,
    FINGERPRINT_LEAD_SOURCE,
    LATE_EDITION_CATALOG_PROOF_MARKER,
    ORIGINAL_SINGLE_MARKER,
    SINGLE_ONLY_RELEASE_CONFIDENCE,
    AlbumChoicePolicy,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.providers.musicbrainz import (
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 9, 25, tzinfo=UTC)
_LEAD = "30000000-0000-4000-8000-000000000001"
_ALBUM_GROUP = "40000000-0000-4000-8000-000000000001"


def _id(number: int) -> str:
    return f"30000000-0000-4000-8000-{number:012d}"


def _release(
    title: str,
    date: str,
    *,
    group_id: str,
    group_date: str | None = None,
    primary: str = "Album",
    secondary: tuple[str, ...] = (),
    artist: str = "Cyndi Lauper",
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id=_id(abs(hash((title, date))) % 10**9),
        title=title,
        date=date,
        country="US",
        status="Official",
        release_group_id=group_id,
        release_group_title=title,
        release_group_first_release_date=group_date or date,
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
            duration_seconds=230.0,
            generated_at=_NOW,
        )
        model = session.get(InventoryRecordModel, inventory.id)
        assert model is not None
        model.title, model.artist, model.album = title, artist, "Pure 80s Dance Party"
        model.album_artist, model.date, model.duration_seconds = "Various Artists", "2005", 230.0
        session.commit()
        return fingerprint.id


def _store_acoustid(factory: SessionFactory, path: Path, fingerprint_id: int, matches) -> None:
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=_NOW,
        )
        job = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint_id,
            identification_run_id=run.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="fingerprint lookup",
            now=_NOW,
        )
        for index, (score, recording_ids) in enumerate(matches):
            work.store_provider_result(
                identification_run_id=run.id,
                provider_lookup_job_id=job.id,
                provider="acoustid",
                result_kind="fingerprint_match",
                external_id=f"acoustid-{index}",
                payload={"score": score, "recording_ids": list(recording_ids)},
                from_cache=False,
                retrieved_at=_NOW,
            )
        work.finish_provider_lookup(job.id, attempt_id=job.attempt_id, status="succeeded", now=_NOW)
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="unresolved",
            summary="fingerprint conflicted with tags",
            now=_NOW,
        )
        session.commit()


def test_fingerprint_leads_are_ordered_and_scoped_to_the_current_fingerprint(
    tmp_path: Path,
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "05 Girls Just Wanna Have Fun.mp3"
    fingerprint_id = _seed(factory, path, title="Girls Just Wanna Have Fun", artist="Cyndi Lauper")
    _store_acoustid(factory, path, fingerprint_id, [(0.91, (_id(2), _LEAD)), (0.99, (_LEAD,))])
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
        assert inventory is not None
        leads = IdentificationWorkRepository(session).fingerprint_recording_leads(
            inventory_record_id=inventory.id, fingerprint_id=fingerprint_id
        )
        other = IdentificationWorkRepository(session).fingerprint_recording_leads(
            inventory_record_id=inventory.id, fingerprint_id=fingerprint_id + 999
        )
    assert leads == ((_LEAD, 0.99), (_id(2), 0.91))
    assert other == ()


def test_fingerprint_lead_is_opened_before_compilation_search_hits(tmp_path: Path) -> None:
    """Cyndi Lauper: all text hits were compilation copies; the fingerprint named the original."""

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "05 Girls Just Wanna Have Fun.mp3"
    fingerprint_id = _seed(factory, path, title="Girls Just Wanna Have Fun", artist="Cyndi Lauper")
    _store_acoustid(factory, path, fingerprint_id, [(0.99, (_LEAD,))])
    album = _release("She's So Unusual", "1983-10-14", group_id=_ALBUM_GROUP)
    compilation = _release(
        "Pure 80s", "2005", group_id=_id(90), secondary=("Compilation",), artist="Various Artists"
    )

    class Provider:
        def __init__(self) -> None:
            self.requested: list[str] = []

        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return tuple(
                MusicBrainzSearchHit(
                    _id(10 + index),
                    "Girls Just Wanna Have Fun",
                    "Cyndi Lauper",
                    230000,
                    1.0,
                    _NOW,
                    False,
                )
                for index in range(12)
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            self.requested.append(recording_id)
            if recording_id == _LEAD:
                return MusicBrainzRecording(
                    _LEAD,
                    "Girls Just Want to Have Fun",
                    "Cyndi Lauper",
                    231000,
                    (album,),
                    _NOW,
                    False,
                )
            return MusicBrainzRecording(
                recording_id,
                "Girls Just Wanna Have Fun",
                "Cyndi Lauper",
                230000,
                (compilation,),
                _NOW,
                False,
            )

    provider = Provider()
    DeepResearchService(
        session_factory=factory, musicbrainz=provider, now=lambda: _NOW, maximum_candidates=2
    ).identify(path)

    assert provider.requested[1] == _LEAD  # first lookup vets the lead; it is also opened first
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=20)
    top = next(c for c in candidates if c.provider_recording_id == _LEAD)
    assert top.album == "She's So Unusual"
    assert FINGERPRINT_LEAD_SOURCE in top.query_summary


def _proposals(
    tmp_path: Path,
    provider: object,
    recording: MusicBrainzRecording,
    matches=(),
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    **kw,
):
    tmp_path.mkdir(parents=True, exist_ok=True)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "01 Track.mp3"  # no explicit artist-title filename to conflict with
    _seed(factory, path, title=recording.title, artist=recording.artist_credit)
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None
    hit = MusicBrainzSearchHit(
        recording.recording_id, recording.title, recording.artist_credit, 230000, 1.0, _NOW, False
    )
    return DeepResearchService(
        session_factory=factory, musicbrainz=provider, now=lambda: _NOW, album_choice_policy=policy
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


def test_original_edition_tracklist_lifts_the_late_edition_rule(tmp_path: Path) -> None:
    """A remaster linked only to a 2021 reissue still belongs to the 1990 album."""

    reissue = _release(
        "Shake Your Money Maker",
        "2021-02-26",
        group_id=_ALBUM_GROUP,
        group_date="1990-01-24",
        artist="The Black Crowes",
    )
    recording = MusicBrainzRecording(
        _LEAD, "Hard to Handle", "The Black Crowes", 230000, (reissue,), _NOW, False
    )

    class WithTracklist:
        def __init__(self, titles: tuple[str, ...]) -> None:
            self.titles = titles
            self.calls: list[tuple[str, int]] = []

        def original_edition_track_titles(self, group_id: str, *, first_release_year: int, **_kw):
            self.calls.append((group_id, first_release_year))
            return self.titles

    listed = WithTracklist(("Twice as Hard", "Hard to Handle"))
    proposals = _proposals(tmp_path / "a", listed, recording)
    album = [p for p in proposals if p.album == "Shake Your Money Maker"]
    assert album and LATE_EDITION_CATALOG_PROOF_MARKER in album[0].query_summary
    assert listed.calls == [(_ALBUM_GROUP, 1990)]

    # 0.7.84 (ruling p): the file's own compilation is dated 2005, so the song came out before
    # the 2021 edition, which is then no "only release": nothing is proposed, as before.
    named = frozenset({_LEAD})
    compiled_earlier = _proposals(
        tmp_path / "f", WithTracklist(("Twice as Hard",)), recording, fingerprint_leads=named
    )
    assert not any(p.album == "Shake Your Money Maker" for p in compiled_earlier)
    # A 2003 edition (before the file's 2005 compilation) whose album's original tracklist does
    # not list the song, of the recording the fingerprint names, is the song's only release:
    # proposed with its own date, never the 1990 album's.
    recording = replace(recording, releases=(replace(reissue, date="2003-02-26"),))
    bonus_only = _proposals(
        tmp_path / "b", WithTracklist(("Twice as Hard",)), recording, fingerprint_leads=named
    )
    edition = [p for p in bonus_only if p.album == "Shake Your Money Maker"]
    assert edition and all((p.original_release_date or "").startswith("2003") for p in edition)
    assert EDITION_ONLY_RELEASE_MARKER in edition[0].query_summary
    # Without the original tracklist (unknown), for a recording the fingerprint does not name (a
    # remaster MusicBrainz links only to a deluxe edition), or under
    # album_choice_edition_only_release=review, nothing is proposed, as before 0.7.84.
    unknown = _proposals(tmp_path / "c", WithTracklist(()), recording, fingerprint_leads=named)
    assert not any(p.album == "Shake Your Money Maker" for p in unknown)
    unnamed = _proposals(tmp_path / "e", WithTracklist(("Twice as Hard",)), recording)
    assert not any(p.album == "Shake Your Money Maker" for p in unnamed)
    held = _proposals(
        tmp_path / "d",
        WithTracklist(("Twice as Hard",)),
        recording,
        policy=AlbumChoicePolicy(edition_only_release="review"),
        fingerprint_leads=named,
    )
    assert not any(p.album == "Shake Your Money Maker" for p in held)


def test_single_no_album_carries_becomes_the_album(tmp_path: Path) -> None:
    single = _release(
        "The Christmas Blues / If I Should Love Again",
        "1953",
        group_id=_id(70),
        primary="Single",
        artist="Dean Martin",
    )
    recording = MusicBrainzRecording(
        _LEAD, "The Christmas Blues", "Dean Martin", 230000, (single,), _NOW, False
    )
    proposals = _proposals(tmp_path / "a", object(), recording, catalogs_consulted=True)
    assert len(proposals) == 1
    assert proposals[0].album == "The Christmas Blues / If I Should Love Again"
    assert proposals[0].original_release_date == "1953"
    assert ORIGINAL_SINGLE_MARKER in proposals[0].query_summary
    assert proposals[0].release_confidence_score == SINGLE_ONLY_RELEASE_CONFIDENCE

    # Without an answer from the catalogs, the absence of an album is not established.
    unconsulted = _proposals(tmp_path / "b", object(), recording, catalogs_consulted=False)
    assert ORIGINAL_SINGLE_MARKER not in unconsulted[0].query_summary


def test_single_later_on_a_catalog_album_takes_the_album(tmp_path: Path) -> None:
    single = _release("Just Like a Pill", "2002", group_id=_id(71), primary="Single", artist="P!nk")
    recording = MusicBrainzRecording(
        _LEAD, "Just Like a Pill", "P!nk", 230000, (single,), _NOW, False
    )
    album = WikidataOriginalAlbumMatch(
        song_entity_id="itunes-track-1",
        title="Just Like a Pill",
        artist="P!nk",
        album_entity_id="itunes-collection-2",
        album="Missundaztood",
        musicbrainz_release_group_id=_ALBUM_GROUP,
        retrieved_at=_NOW,
        from_cache=False,
        release_date="2001-11-20",
        provider_key="itunes",
        provider_name="Apple Music catalog",
        collection_verified=True,
        musicbrainz_classification_verified=True,
    )
    proposals = _proposals(
        tmp_path,
        object(),
        recording,
        (album,),
        catalogs_consulted=True,
        catalog_song_albums=(album,),
    )
    assert proposals[0].album == "Missundaztood"
    assert not any(ORIGINAL_SINGLE_MARKER in p.query_summary for p in proposals)


def test_fingerprint_leads_never_admit_a_different_song(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "05 Red Red Wine.mp3"
    fingerprint_id = _seed(factory, path, title="Red Red Wine", artist="UB40")
    _store_acoustid(factory, path, fingerprint_id, [(0.98, (_LEAD,))])

    class Provider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return ()

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            album = _release(
                "Into the Light", "1986", group_id=_ALBUM_GROUP, artist="Chris de Burgh"
            )
            return MusicBrainzRecording(
                recording_id, "The Lady in Red", "Chris de Burgh", 230000, (album,), _NOW, False
            )

    DeepResearchService(session_factory=factory, musicbrainz=Provider(), now=lambda: _NOW).identify(
        path
    )
    with factory() as session:
        assert not IdentificationReviewRepository(session).list_current_candidates(path, limit=5)
        assert session.scalar(select(InventoryRecordModel.id)) is not None


def test_replace_keeps_helper_import_used() -> None:
    assert replace(_release("A", "1990", group_id=_ALBUM_GROUP), title="B").title == "B"


def test_album_after_the_files_own_compilation_is_marked_as_a_possible_debut(
    tmp_path: Path,
) -> None:
    from beatneat.application.release_policy import SOURCE_COMPILATION_DEBUT_MARKER

    album = _release("Shadows and Light", "1992", group_id=_ALBUM_GROUP, artist="Wilson Phillips")
    recording = MusicBrainzRecording(
        _LEAD, "Daniel", "Wilson Phillips", 230000, (album,), _NOW, False
    )
    # _seed tags the file as a Various Artists compilation dated 2005; use an earlier date.
    tmp_path.mkdir(parents=True, exist_ok=True)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "01 Track.mp3"
    _seed(factory, path, title="Daniel", artist="Wilson Phillips")
    with factory() as session:
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None
        model.date, model.album = "1991", "Two Rooms"
        session.commit()
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None
    hit = MusicBrainzSearchHit(_LEAD, "Daniel", "Wilson Phillips", 230000, 1.0, _NOW, False)
    proposals = DeepResearchService(
        session_factory=factory, musicbrainz=object(), now=lambda: _NOW
    )._proposals(
        inventory,
        [(recording, TrackCue("Daniel", "Wilson Phillips", "current tags"), hit, 0.95)],
        (),
    )
    assert SOURCE_COMPILATION_DEBUT_MARKER in proposals[0].query_summary
