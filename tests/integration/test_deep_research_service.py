"""Cue-driven Deep Research integration behavior without live provider requests."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from beatneat.application.deep_research_service import (
    DeepResearchService,
    TrackCue,
    _album_display_title_without_edition,
    _album_match_has_direct_original_release,
    _album_titles_equivalent_for_original_release,
    _artist_similarity,
    _duration_similarity,
    _has_current_soundtrack_debut_conflict,
    _matching_album_web_result,
    _research_identity_agrees,
    _retained_exact_fingerprint_proposals,
    _split_artist_title,
    _variant_label,
    _web_album_evidence,
    _web_album_rank_bonus,
    _without_variant,
    research_cues,
)
from beatneat.application.identification_service import IdentificationService
from beatneat.application.release_policy import (
    SOUNDTRACK_DEBUT_MARKER,
    VA_ORIGINAL_MARKER,
    AlbumChoicePolicy,
)
from beatneat.automation.service import _full_auto_candidate_has_canonical_original_release
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderLookupAttemptModel,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.acoustid import AcoustIdLookup, AcoustIdMatch
from beatneat.providers.http import ProviderHttpError, ProviderResponseError
from beatneat.providers.musicbrainz import (
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzReleaseGroupClassification,
    MusicBrainzSearchHit,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_RECORDING_ID = "12345678-1234-4234-9234-123456789abc"
_RELEASE_ID = "87654321-4321-4321-8321-cba987654321"
_GROUP_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


@pytest.mark.parametrize(
    ("context", "hinted_ms", "other_ms", "expected_hint"),
    [
        ("same_performer", 240000, 180000, False),
        ("same_performer", 120000, 180000, False),
        ("same_performer", 240000, None, False),
        ("same_performer", None, 180000, True),
        ("same_performer", 181000, 180000, True),
        ("same_performer", 240000, 250000, True),
        ("different_performer", 240000, 180000, True),
        ("explicit_filename", 240000, 180000, True),
        ("unknown_local_duration", 240000, 180000, True),
        ("fingerprint_duration", 240000, 180000, False),
    ],
)
def test_research_duration_conflict_precedes_album_hint_without_identity_override(
    tmp_path: Path,
    context: str,
    hinted_ms: int | None,
    other_ms: int | None,
    expected_hint: bool,
) -> None:
    """Use the existing anomaly threshold for budget ordering, never as approval."""
    now = datetime(2026, 9, 14, tzinfo=UTC)
    path = tmp_path / (
        "Local Artist - Shared Song.mp3" if context == "explicit_filename" else "01 Shared Song.mp3"
    )
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=now)
    with factory() as session:
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None
        model.title = "Shared Song"
        model.artist = "Unrelated Ensemble" if context == "explicit_filename" else "Local Artist"
        model.album = "Various Artists"
        model.duration_seconds = (
            None if context in {"unknown_local_duration", "fingerprint_duration"} else 180.0
        )
        model.fingerprint_duration_seconds = None if context == "unknown_local_duration" else 180.0
        session.commit()
    hinted = MusicBrainzSearchHit(
        _RECORDING_ID,
        "Shared Song",
        "Local Artist",
        hinted_ms,
        1.0,
        now,
        False,
        original_album_hint=True,
    )
    other = replace(
        hinted,
        recording_id="99999999-9999-4999-8999-999999999999",
        artist_credit=(
            "Unrelated Ensemble"
            if context == "explicit_filename"
            else "Other Artist"
            if context == "different_performer"
            else "Local Artist"
        ),
        duration_ms=other_ms,
        original_album_hint=False,
    )

    class Provider:
        def __init__(self) -> None:
            self.requested: list[str] = []

        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return hinted, other

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            self.requested.append(recording_id)
            hit = hinted if recording_id == hinted.recording_id else other
            # No release proof: research priority must not manufacture a proposal or apply.
            return MusicBrainzRecording(
                recording_id, hit.title, hit.artist_credit, hit.duration_ms, (), now, False
            )

    provider = Provider()
    DeepResearchService(
        session_factory=factory, musicbrainz=provider, now=lambda: now, maximum_candidates=1
    ).identify(path)
    # The first dossier follows the ordering rule; when it lacks any album or single, a
    # further same-performer hit may be opened (adaptive budget), never before it.
    assert provider.requested[0] == (hinted.recording_id if expected_hint else other.recording_id)
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=20)
    assert all(c.status == "proposed" for c in candidates)


@pytest.mark.parametrize(
    ("filename", "tag_title", "tag_artist", "title", "artist", "expected"),
    [
        ("01 Song.mp3", "Song", "The Local Artist", "Song", "Local Artist", True),
        ("01 Song.mp3", "Song", "Local Artist", "Unrelated", "Local Artist", False),
        ("01 Song.mp3", "Song", "Local Artist", "Song", "Other Artist", False),
        ("01 Song.mp3", None, "Local Artist", "Song", "Local Artist", False),
        ("01 Song.mp3", "Song", None, "Song", "Other Artist", False),
        ("01 Song.mp3", "Song", "Various Artists", "Song", "Various Artists", False),
        ("01 Song.mp3", "Song", "[Unknown Artist]", "Song", "Unknown Artist", False),
        ("Local Artist - Song.mp3", "Wrong", "Wrong", "Song", "Local Artist", True),
        ("Local Artist - Song.mp3", "Song", "Other Artist", "Song", "Other Artist", False),
        (
            "Local Artist - Song (Live).mp3",
            "Song",
            "Local Artist",
            "Different",
            "Local Artist",
            False,
        ),
    ],
)
def test_research_priority_is_not_an_identity_override(
    tmp_path: Path,
    filename: str,
    tag_title: str | None,
    tag_artist: str | None,
    title: str,
    artist: str,
    expected: bool,
) -> None:
    path = tmp_path / filename
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=datetime(2026, 9, 14, tzinfo=UTC))
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None
    inventory = replace(inventory, title=tag_title, artist=tag_artist)
    assert _research_identity_agrees(inventory, title=title, artist=artist) is expected


@pytest.mark.parametrize("context", ["tags", "alias", "filename", "missing_duration"])
def test_named_performer_search_precedes_other_performer_album_hint(
    tmp_path: Path, context: str
) -> None:
    """A title-only cover's Album hint must not exhaust the named performer's budget."""
    now = datetime(2026, 9, 14, tzinfo=UTC)
    path = tmp_path / (
        "Local Artist - Shared Song.mp3" if context == "filename" else "01 Shared Song.mp3"
    )
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=now)
    with factory() as session:
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None
        model.title = "Shared Song"
        model.artist = "Stale Artist" if context == "filename" else "Local Artist"
        model.album = "Various Artists"
        session.commit()
    local = MusicBrainzSearchHit(
        _RECORDING_ID,
        "Shared Song",
        "The Local Artist" if context == "alias" else "Local Artist",
        None if context == "missing_duration" else 178000,
        1.0,
        now,
        False,
    )
    other = replace(
        local,
        recording_id="99999999-9999-4999-8999-999999999999",
        artist_credit="Other Performer",
        duration_ms=180000,
        original_album_hint=True,
    )

    class Provider:
        requested: list[str]

        def __init__(self) -> None:
            self.requested = []

        def search_recordings(self, **kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (local,) if kwargs.get("artist") else (other, local)

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            self.requested.append(recording_id)
            hit = local if recording_id == local.recording_id else other
            release = MusicBrainzRelease(
                _RELEASE_ID,
                "First Album",
                "1980",
                "US",
                "Official",
                _GROUP_ID,
                "First Album",
                "1980",
                (),
                "Album",
                hit.artist_credit,
            )
            return MusicBrainzRecording(
                recording_id, hit.title, hit.artist_credit, 180000, (release,), now, False
            )

    provider = Provider()
    outcome = DeepResearchService(
        session_factory=factory, musicbrainz=provider, now=lambda: now
    ).identify(path)
    assert provider.requested[0] == local.recording_id
    assert outcome.disposition == "review_required"
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=20)
    # v0.7.4: a credit that differs only by a leading "The" keeps the file's spelling.
    assert any(c.artist == "Local Artist" and c.album == "First Album" for c in candidates)
    assert all(c.status == "proposed" for c in candidates)


@pytest.mark.parametrize("local_context", ["collection", "canonical_artist_conflict"])
def test_original_album_early_stop_requires_agreeing_canonical_performer(
    tmp_path: Path, local_context: str
) -> None:
    now = datetime(2026, 9, 14, tzinfo=UTC)
    path = tmp_path / "01 Shared Song.mp3"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=now)
    with factory() as session:
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None
        model.title, model.artist, model.album = "Shared Song", "Local Artist", "Various Artists"
        session.commit()
    first = MusicBrainzSearchHit(
        _RECORDING_ID,
        "Shared Song",
        "Local Artist",
        180000,
        1.0,
        now,
        False,
        original_album_hint=True,
    )
    second = replace(
        first,
        recording_id="99999999-9999-4999-8999-999999999999",
        artist_credit="Other Performer" if local_context == "collection" else "Local Artist",
        duration_ms=179000,
        original_album_hint=False,
    )

    class Provider:
        def __init__(self) -> None:
            self.requested: list[str] = []

        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return first, second

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            self.requested.append(recording_id)
            hit = first if recording_id == first.recording_id else second
            artist = (
                "Other Performer"
                if recording_id == first.recording_id
                and local_context == "canonical_artist_conflict"
                else hit.artist_credit
            )
            secondary = (
                ("Compilation",)
                if recording_id == first.recording_id and local_context == "collection"
                else ()
            )
            release = MusicBrainzRelease(
                _RELEASE_ID,
                "Some Album",
                "1980",
                "US",
                "Official",
                _GROUP_ID,
                "Some Album",
                "1980",
                secondary,
                "Album",
                artist,
            )
            return MusicBrainzRecording(
                recording_id, hit.title, artist, hit.duration_ms, (release,), now, False
            )

    provider = Provider()
    DeepResearchService(session_factory=factory, musicbrainz=provider, now=lambda: now).identify(
        path
    )
    assert provider.requested == [first.recording_id, second.recording_id]


@pytest.mark.parametrize("engine", ["deep", "fingerprint"])
@pytest.mark.parametrize(
    ("release_title", "group_title", "own_title", "group_rule"),
    [
        ("First Album", "First Album (Deluxe Edition)", "First Album", "First Album"),
        ("First Album", "First Album [Expanded Edition]", "First Album", "First Album"),
        ("First Album", "FIRST ALBUM (Remastered)", "First Album", "First Album"),
        ("First Album", "First Album (25th Anniversary Edition)", "First Album", "First Album"),
        ("First Album (Deluxe Edition)", "First Album", "First Album", "First Album"),
        ("First Album", "First Album (Acoustic)", "First Album", "First Album (Acoustic)"),
        (
            "First Album",
            "Different Album (Deluxe Edition)",
            "First Album",
            "Different Album (Deluxe Edition)",
        ),
        ("First Album (Deluxe Edition)", None, "First Album", "First Album (Deluxe Edition)"),
        # 0.7.91 (group 37): the release group named after another edition.
        ("Rated R", "R", "Rated R", "R"),
        ("Steam", "Na Na Hey Hey Kiss Him Goodbye", "Steam", "Na Na Hey Hey Kiss Him Goodbye"),
        ("Rumours (Super Deluxe Edition)", "Rumours", "Rumours", "Rumours"),
        (
            "Unplugged (Acoustic Version)",
            None,
            "Unplugged (Acoustic Version)",
            "Unplugged (Acoustic Version)",
        ),
    ],
)
@pytest.mark.parametrize("source", ["release_title", "release_group_title"])
def test_exact_release_title_does_not_inherit_group_reissue_suffix(
    tmp_path: Path,
    engine: str,
    release_title: str,
    group_title: str | None,
    own_title: str,
    group_rule: str,
    source: str,
) -> None:
    """0.7.91 (group 37, ``album_title_source``): the release's own title, a trailing edition
    qualifier removed (default); before, the release group's title, a reissue suffix the
    release lacks never added."""

    expected = own_title if source == "release_title" else group_rule
    recording, release, _match = _corroboration_fixture("itunes", _GROUP_ID)
    release = replace(release, title=release_title, release_group_title=group_title)
    recording = replace(recording, releases=(release,))
    path = tmp_path / "Example Artist - Song Album.mp3"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=recording.retrieved_at)
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None
    provider = FakeDeepResearchProvider(recording.retrieved_at)
    if engine == "deep":
        proposals = DeepResearchService(
            session_factory=factory,
            musicbrainz=provider,
            now=lambda: recording.retrieved_at,
            album_choice_policy=AlbumChoicePolicy(album_title_source=source),  # type: ignore[arg-type]
        )._proposals(
            inventory,
            [
                (
                    recording,
                    TrackCue("Song Album", "Example Artist", "filename"),
                    MusicBrainzSearchHit(
                        _RECORDING_ID,
                        "Song Album",
                        "Example Artist",
                        180000,
                        1.0,
                        recording.retrieved_at,
                        False,
                    ),
                    1.0,
                )
            ],
            (),
        )
    else:
        proposals = IdentificationService(
            session_factory=factory,
            acoustid=None,
            musicbrainz=provider,
            now=lambda: recording.retrieved_at,
            album_title_source=source,  # type: ignore[arg-type]
        )._proposals(
            inventory,
            AcoustIdLookup(
                (AcoustIdMatch(_GROUP_ID, 1.0, (_RECORDING_ID,)),), recording.retrieved_at, False
            ),
            {_RECORDING_ID: recording},
        )
    assert proposals[0].album == expected
    assert proposals[0].provider_release_id == release.release_id
    assert proposals[0].release_group_id == release.release_group_id
    assert proposals[0].release_date == release.date
    assert proposals[0].original_release_date == release.release_group_first_release_date


def _corroboration_fixture(
    provider: str, group_id: str | None
) -> tuple[MusicBrainzRecording, MusicBrainzRelease, WikidataOriginalAlbumMatch]:
    now = datetime(2026, 9, 12, tzinfo=UTC)
    release = MusicBrainzRelease(
        _RELEASE_ID,
        "Song Album",
        "1989",
        "US",
        "Official",
        _GROUP_ID,
        "Song Album",
        "1989",
        (),
        "Album",
        "Example Artist",
    )
    recording = MusicBrainzRecording(
        _RECORDING_ID, "Song Album", "Example Artist", 180000, (release,), now, False
    )
    match = WikidataOriginalAlbumMatch(
        "song-1",
        "Song Album",
        "Example Artist",
        "album-1",
        "Song Album",
        group_id,
        now,
        False,
        release_date="1989",
        provider_key=provider,
        provider_name=provider,
        performer_album_verified=provider == "wikidata",
    )
    return recording, release, match


@pytest.mark.parametrize(
    "context", ["same", "strong", "different", "late", "soundtrack", "version", "unknown_date"]
)
def test_independent_proof_survives_weak_corroborating_recording(
    tmp_path: Path, context: str
) -> None:
    recording, release, match = _corroboration_fixture("wikidata", _GROUP_ID)
    release = replace(release, title="First Album", release_group_title="First Album")
    if context == "different":
        release = replace(release, title="Different Album", release_group_title="Different Album")
    elif context == "late":
        release = replace(release, date="2010")
    elif context == "unknown_date":
        release = replace(release, date=None)
    releases = (release,)
    if context == "soundtrack":
        releases += (
            replace(
                release,
                release_id="cccccccc-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                release_group_id="dddddddd-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                title="Earlier Film",
                release_group_title="Earlier Film",
                date="1984",
                release_group_first_release_date="1984",
                secondary_types=("Soundtrack",),
            ),
        )
    recording = replace(
        recording,
        duration_ms=198547 if context == "strong" else (150000 if context == "version" else 185000),
        releases=releases,
    )
    wiki = replace(
        match, song_entity_id="Q1", album_entity_id="Q2", album="First Album", album_kind="studio"
    )
    apple = replace(
        wiki,
        provider_key="itunes",
        provider_name="Apple Music catalog",
        song_entity_id="itunes-track-1",
        album_entity_id="itunes-collection-2",
        musicbrainz_release_group_id=None,
        duration_ms=198547,
        collection_verified=True,
        album_kind=None,
    )
    path = tmp_path / "Example Artist - Song Album.mp3"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=recording.retrieved_at, duration=198.5)
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None
    proposals = DeepResearchService(
        session_factory=factory,
        musicbrainz=FakeDeepResearchProvider(recording.retrieved_at),
        now=lambda: recording.retrieved_at,
    )._proposals(
        inventory,
        [
            (
                recording,
                TrackCue("Song Album", "Example Artist", "filename"),
                MusicBrainzSearchHit(
                    _RECORDING_ID,
                    "Song Album",
                    "Example Artist",
                    198547 if context == "strong" else 185000,
                    1.0,
                    recording.retrieved_at,
                    False,
                ),
                1.0 if context == "strong" else 0.84,
            )
        ],
        (wiki, apple),
    )
    alternatives = [p for p in proposals if p.provider == "independent-original-album"]
    assert proposals
    assert all("corroborating-catalog policy v1" in p.query_summary for p in proposals)
    if context in {"same", "strong"}:
        assert len(alternatives) == 1
        if context == "same":
            assert proposals[0] is alternatives[0]
        else:
            assert proposals[0].provider == "musicbrainz-deep-research"
        assert alternatives[0].recording_confidence_score == 0.98
        assert alternatives[0].provider_recording_id == "itunes-track-1"
        assert any(p.provider == "musicbrainz-deep-research" for p in proposals)
    else:
        assert not alternatives


def test_late_edition_with_store_inclusion_only_is_not_the_original_album(
    tmp_path: Path,
) -> None:
    """A deluxe-only bonus track must not inherit the original album via Apple inclusion."""

    recording, release, match = _corroboration_fixture("wikidata", _GROUP_ID)
    late = replace(
        release, title="First Album", release_group_title="First Album", date="2022-09-30"
    )
    recording = replace(recording, duration_ms=185000, releases=(late,))
    apple = replace(
        match,
        provider_key="itunes",
        provider_name="Apple Music catalog",
        song_entity_id="itunes-track-1",
        album_entity_id="itunes-collection-2",
        album="First Album",
        album_kind=None,
        musicbrainz_release_group_id=None,
        duration_ms=185000,
        collection_verified=True,
        performer_album_verified=False,
    )
    path = tmp_path / "Example Artist - Song Album.mp3"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=recording.retrieved_at, duration=185.0)
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None
    proposals = DeepResearchService(
        session_factory=factory,
        musicbrainz=FakeDeepResearchProvider(recording.retrieved_at),
        now=lambda: recording.retrieved_at,
    )._proposals(
        inventory,
        [
            (
                recording,
                TrackCue("Song Album", "Example Artist", "filename"),
                MusicBrainzSearchHit(
                    _RECORDING_ID,
                    "Song Album",
                    "Example Artist",
                    185000,
                    1.0,
                    recording.retrieved_at,
                    False,
                ),
                0.84,
            )
        ],
        (apple,),
    )

    # 0.7.84 (ruling p): the album's original tracklist is unknown here, so nothing tells this
    # deluxe-only track from a remaster MusicBrainz links only to the reissue: still no proposal
    # (test_original_edition_tracklist_lifts_the_late_edition_rule has the known tracklist).
    assert not any(
        p.provider == "musicbrainz-deep-research" and p.provider_release_id == late.release_id
        for p in proposals
    )


@pytest.mark.parametrize("reference_ms", [180000, 192000, 240000, 120000, None])
@pytest.mark.parametrize("scope", ["exact", "artist", "title", "album", "unverified", "direct"])
def test_web_only_album_retains_reference_duration_conflict(
    tmp_path: Path, reference_ms: int | None, scope: str
) -> None:
    recording, _release, match = _corroboration_fixture("wikidata", _GROUP_ID)
    recording = replace(
        recording,
        releases=(replace(_release, title="First Album", release_group_title="First Album"),)
        if scope == "direct"
        else (),
    )
    wiki = replace(
        match, song_entity_id="Q1", album_entity_id="Q2", album="First Album", album_kind="studio"
    )
    apple = replace(
        wiki,
        provider_key="itunes",
        provider_name="Apple Music catalog",
        song_entity_id="itunes-track-1",
        album_entity_id="itunes-collection-2",
        musicbrainz_release_group_id=None,
        duration_ms=reference_ms,
        collection_verified=True,
        album_kind=None,
    )
    if scope in {"artist", "title", "album"}:
        apple = replace(apple, **{scope: "Unrelated identity"})
    elif scope == "unverified":
        apple = replace(apple, collection_verified=False)
    path = tmp_path / "Example Artist - Song Album.mp3"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=recording.retrieved_at)
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None
    proposals = DeepResearchService(
        session_factory=factory,
        musicbrainz=FakeDeepResearchProvider(recording.retrieved_at),
        now=lambda: recording.retrieved_at,
    )._proposals(
        inventory,
        [
            (
                recording,
                TrackCue("Song Album", "Example Artist", "filename"),
                MusicBrainzSearchHit(
                    _RECORDING_ID,
                    "Song Album",
                    "Example Artist",
                    180000,
                    1.0,
                    recording.retrieved_at,
                    False,
                ),
                1.0,
            )
        ],
        (wiki, apple),
    )
    candidate = next(p for p in proposals if p.provider == "musicbrainz-deep-research")
    conflicts = [e for e in candidate.evidence if e.kind == "original_album_version_duration"]
    assert bool(conflicts) == (scope == "exact" and reference_ms in {240000, 120000})
    if conflicts:
        assert not conflicts[0].supports
        assert "version" in conflicts[0].summary.casefold()
        # Song origin and exact version are separate: no unsupported alternative album,
        # damaged-source verdict, or erasure of the sourced originating-album statement.
        assert candidate.album == "First Album"
        assert "structured originating studio album relationship" in candidate.query_summary
        assert "exact version unverified" in candidate.query_summary


@pytest.mark.parametrize("provider", ["itunes", "wikidata", "musicbrainz"])
def test_conflicting_release_group_cannot_be_overridden_by_same_album_title(provider: str) -> None:
    recording, release, match = _corroboration_fixture(
        provider, "bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    )
    assert (
        _matching_album_web_result(recording=recording, release=release, matches=(match,)) is None
    )
    assert not _album_match_has_direct_original_release(
        match,
        [
            (
                recording,
                TrackCue("Song Album", "Example Artist", "filename"),
                MusicBrainzSearchHit(
                    _RECORDING_ID,
                    "Song Album",
                    "Example Artist",
                    180000,
                    1.0,
                    recording.retrieved_at,
                    False,
                ),
                1.0,
            )
        ],
    )


@pytest.mark.parametrize("group_id", [_GROUP_ID, None])
def test_unclassified_single_cannot_supply_album_evidence(group_id: str | None) -> None:
    recording, release, match = _corroboration_fixture("musicbrainz-single", group_id)
    for context in (release, None):
        assert (
            _matching_album_web_result(recording=recording, release=context, matches=(match,))
            is None
        )


@pytest.mark.parametrize("provider", ["musicbrainz", "musicbrainz-single", "unknown-catalog"])
def test_same_or_unknown_provider_cannot_supply_independent_rank_bonus(provider: str) -> None:
    recording, release, match = _corroboration_fixture(provider, _GROUP_ID)
    assert _web_album_rank_bonus(release, match) == 0.0
    assert _web_album_rank_bonus(None, match) == 0.0
    for context in (release, None):
        evidence = _web_album_evidence(recording, context, match)
        assert all("independently" not in item.summary for item in evidence)
        assert all(item.weight <= 0.82 for item in evidence)


@pytest.mark.parametrize("provider", ["itunes", "wikidata"])
@pytest.mark.parametrize("group_id", [_GROUP_ID, None])
def test_valid_independent_album_evidence_keeps_its_rank_and_identity(
    provider: str, group_id: str | None
) -> None:
    recording, release, match = _corroboration_fixture(provider, group_id)
    assert (
        _matching_album_web_result(recording=recording, release=release, matches=(match,)) is match
    )
    assert _web_album_rank_bonus(release, match) == (0.18 if group_id else 0.14)
    assert _web_album_rank_bonus(None, match) == 0.20


@pytest.mark.parametrize("independent_first", [True, False])
def test_internal_classification_does_not_hide_available_independent_corroboration(
    independent_first: bool,
) -> None:
    recording, release, internal = _corroboration_fixture("musicbrainz", _GROUP_ID)
    independent = replace(internal, provider_key="itunes", provider_name="Apple Music catalog")
    matches = (independent, internal) if independent_first else (internal, independent)
    assert (
        _matching_album_web_result(recording=recording, release=release, matches=matches)
        is independent
    )


@pytest.mark.parametrize("provider", ["musicbrainz", "itunes", "wikidata"])
def test_proposal_records_actual_independent_catalog_provenance(
    tmp_path: Path, provider: str
) -> None:
    recording, release, match = _corroboration_fixture(provider, _GROUP_ID)
    path = tmp_path / "Example Artist - Song Album.mp3"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=recording.retrieved_at)
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None
    proposals = DeepResearchService(
        session_factory=factory,
        musicbrainz=FakeDeepResearchProvider(recording.retrieved_at),
        now=lambda: recording.retrieved_at,
    )._proposals(
        inventory,
        [
            (
                recording,
                TrackCue("Song Album", "Example Artist", "filename"),
                MusicBrainzSearchHit(
                    _RECORDING_ID,
                    "Song Album",
                    "Example Artist",
                    180000,
                    1.0,
                    recording.retrieved_at,
                    False,
                ),
                1.0,
            )
        ],
        (match,),
    )
    assert proposals[0].provider_release_id == release.release_id
    assert ("independent structured catalog evidence" in proposals[0].query_summary) == (
        provider in {"itunes", "wikidata"}
    )


def _original_album_classification(
    *,
    now: datetime,
    artist: str,
    album: str,
    group_id: str = _GROUP_ID,
    first_release_date: str = "1984",
) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
    return (
        MusicBrainzReleaseGroupClassification(
            release_group_id=group_id,
            title=album,
            artist_credit=artist,
            first_release_date=first_release_date,
            primary_type="Album",
            secondary_types=(),
            retrieved_at=now,
            from_cache=False,
        ),
    )


def test_album_edition_suffix_matches_canonical_original_release() -> None:
    now = datetime(2026, 9, 3, tzinfo=UTC)
    release = MusicBrainzRelease(
        release_id=_RELEASE_ID,
        title="Turn Back the Clock",
        date="1988-01-11",
        country="GB",
        status="Official",
        release_group_id=_GROUP_ID,
        release_group_title="Turn Back the Clock",
        release_group_first_release_date="1988-01-11",
        secondary_types=(),
        primary_type="Album",
    )
    recording = MusicBrainzRecording(
        recording_id=_RECORDING_ID,
        title="Shattered Dreams",
        artist_credit="Johnny Hates Jazz",
        duration_ms=209000,
        releases=(release,),
        retrieved_at=now,
        from_cache=False,
    )
    remastered_catalog_match = WikidataOriginalAlbumMatch(
        song_entity_id="itunes-track-1",
        title="Shattered Dreams",
        artist="Johnny Hates Jazz",
        album_entity_id="itunes-album-1",
        album="Turn Back the Clock (Remastered)",
        musicbrainz_release_group_id=None,
        retrieved_at=now,
        from_cache=False,
        release_date="1988-01-11",
        genre="Pop",
        provider_key="itunes",
        provider_name="Apple Music catalog",
        provider_url="https://music.apple.com/album/1",
    )

    selected = _matching_album_web_result(
        recording=recording,
        release=release,
        matches=(remastered_catalog_match,),
    )

    assert selected is remastered_catalog_match
    assert _album_titles_equivalent_for_original_release(
        "Turn Back the Clock (Remastered)", "Turn Back the Clock"
    )


def test_original_album_display_title_removes_only_known_edition_suffix() -> None:
    assert _album_display_title_without_edition("Love Zone (Expanded Edition)") == "Love Zone"
    assert _album_display_title_without_edition("Gold (UK Version)") == "Gold"
    assert _album_display_title_without_edition("H2O") == "H2O"
    assert not _album_titles_equivalent_for_original_release(
        "Turn Back the Clockwork", "Turn Back the Clock"
    )


@pytest.mark.parametrize(
    ("local_credit", "catalogue_credit"),
    (
        ("Patty Smyth", "Scandal featuring Patty Smyth"),
        ("MAGIC!", "Magic"),
        ("Mike + The Mechanics", "Mike and the Mechanics"),
    ),
)
def test_artist_alias_similarity_supports_canonical_original_album_research(
    local_credit: str,
    catalogue_credit: str,
) -> None:
    assert _artist_similarity(local_credit, catalogue_credit) >= 0.90


class FakeDeepResearchProvider:
    def __init__(self, now: datetime) -> None:
        self.now = now
        self.searches: list[tuple[str, str | None]] = []
        self.recordings: list[str] = []

    def search_recordings(
        self,
        *,
        title: str,
        artist: str | None = None,
        limit: int = 10,
        is_cancelled: object = None,
    ) -> tuple[MusicBrainzSearchHit, ...]:
        self.searches.append((title, artist))
        return (
            MusicBrainzSearchHit(
                recording_id=_RECORDING_ID,
                title="Me So Horny",
                artist_credit="The 2 Live Crew",
                duration_ms=240000,
                score=0.98,
                retrieved_at=self.now,
                from_cache=False,
            ),
        )

    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        self.recordings.append(recording_id)
        return MusicBrainzRecording(
            recording_id=recording_id,
            title="Me So Horny",
            artist_credit="The 2 Live Crew",
            duration_ms=240000,
            releases=(
                MusicBrainzRelease(
                    release_id=_RELEASE_ID,
                    title="As Nasty as They Wanna Be",
                    date="1989-02-07",
                    country="US",
                    status="Official",
                    release_group_id=_GROUP_ID,
                    release_group_title="As Nasty as They Wanna Be",
                    release_group_first_release_date="1989-02-07",
                    secondary_types=(),
                    primary_type="Album",
                ),
            ),
            retrieved_at=self.now,
            from_cache=False,
            genres=("Miami Bass",),
        )


def _seed_fingerprinted_track(
    session_factory: SessionFactory,
    path: Path,
    *,
    now: datetime,
    duration: float = 180.0,
) -> None:
    with session_factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=1234, modified_time_ns=5678, status="ok"
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=duration,
            generated_at=now,
        )
        session.commit()


def test_deep_research_resolves_filename_with_duration_and_original_album(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 7, tzinfo=UTC)
    path = tmp_path / "2 Live Crew - Me So horny.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title=None,
            artist=None,
            album="As Nasty as They Wanna Be",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=239.2,
            bitrate=192000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=239.2,
            generated_at=now,
        )
        session.commit()

    provider = FakeDeepResearchProvider(now)
    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=provider,
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    assert outcome.candidate_count >= 1
    assert provider.searches[0] == ("Me So horny", "2 Live Crew")
    assert len(provider.searches) == 1
    assert provider.recordings == [_RECORDING_ID]
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=20)
        dossier = IdentificationReviewRepository(session).get_dossier(candidates[0].id)
        run = session.scalar(select(IdentificationRunModel))
        attempts = session.scalars(select(ProviderLookupAttemptModel)).all()
    assert candidates[0].album == "As Nasty as They Wanna Be"
    assert candidates[0].provider == "musicbrainz-deep-research"
    assert candidates[0].genre == "Miami Bass"
    assert dossier is not None
    duration = next(item for item in dossier.evidence if item.kind == "duration_integrity")
    assert duration.supports
    assert "Local duration 239.2 s; expected 240.0 s" in duration.summary
    assert run is not None and run.resolver_version == "42-identification-fixes"
    assert "performer-priority policy v1" in candidates[0].query_summary
    assert run.final_disposition == "review_required"
    assert {attempt.status for attempt in attempts} == {"succeeded"}


def test_deep_research_compares_the_decoded_length_when_the_header_refutes_it(
    tmp_path: Path,
) -> None:
    """0.7.20: a bogus 32 kbps first frame made the header claim six times the real
    length; research compared it with MusicBrainz and reported a +500 % anomaly."""

    now = datetime(2026, 9, 29, tzinfo=UTC)
    path = tmp_path / "2 Live Crew - Me So horny.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=1234, modified_time_ns=5678, status="ok"
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title=None,
            artist=None,
            album="As Nasty as They Wanna Be",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=1435.2,
            bitrate=32000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=239.2,
            generated_at=now,
        )
        session.commit()

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=FakeDeepResearchProvider(now),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    note = "Header duration 1435.2 s disagrees with the decoded 239.2 s"
    assert note in outcome.summary
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        candidates = review.list_current_candidates(path, limit=20)
        dossier = review.get_dossier(candidates[0].id)
        item = review.get_queue_item(path)
    assert dossier is not None and item is not None
    duration = next(item for item in dossier.evidence if item.kind == "duration_integrity")
    assert duration.supports
    assert duration.summary.startswith("No material anomaly: Local duration 239.2 s; expected")
    assert note in duration.summary
    # Review names the unreliable header instead of a +500 % anomaly.
    assert item.duration_kind == "header"
    assert item.duration_header_seconds == 1435.2
    assert (item.duration_local_seconds, item.duration_expected_seconds) == (239.2, 240.0)
    assert "Duration note (unreliable file header)" in item.reason


@pytest.mark.parametrize(
    "existing_album", [None, "As Nasty as They Wanna Be", " as nasty AS they wanna be "]
)
def test_deep_research_reuses_identity_agreeing_fingerprint_cohort_without_provider_calls(
    tmp_path: Path,
    existing_album: str | None,
) -> None:
    now = datetime(2026, 8, 7, tzinfo=UTC)
    first = tmp_path / "2 Live Crew - Me So Horny.mp3"
    second = tmp_path / "The 2 Live Crew - Me So Horny.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "cohort.sqlite3"))
    _seed_fingerprinted_track(session_factory, first, now=now, duration=240.0)
    _seed_fingerprinted_track(session_factory, second, now=now, duration=240.0)
    if existing_album is not None:
        with session_factory() as session:
            inventory = InventoryRepository(session).get_by_path(second)
            assert inventory is not None
            model = session.get(InventoryRecordModel, inventory.id)
            assert model is not None
            model.album = existing_album
            model.album_artist = "The 2 Live Crew"
            session.commit()

    first_outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=FakeDeepResearchProvider(now),
        now=lambda: now,
    ).identify(first)
    assert first_outcome.disposition == "review_required"

    class ProviderMustNotRun:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            pytest.fail("A matching fingerprint cohort must bypass duplicate provider search.")

        def recording(self, _recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            pytest.fail("A matching fingerprint cohort must bypass duplicate provider lookup.")

    second_outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=ProviderMustNotRun(),
        now=lambda: now,
    ).identify(second)

    assert second_outcome.disposition == "review_required"
    assert "same Chromaprint payload and duration" in second_outcome.summary
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(
            second, limit=10
        )
        dossier = IdentificationReviewRepository(session).get_dossier(candidates[0].id)
    assert candidates[0].album == "As Nasty as They Wanna Be"
    assert dossier is not None
    assert any(item.kind == "fingerprint_cohort_original_release" for item in dossier.evidence)


def test_deep_research_web_album_evidence_promotes_original_album_over_sparse_recording(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 8, tzinfo=UTC)
    path = tmp_path / "2 Live Crew - Me So horny.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=229.2)
    sparse_id = "11111111-1111-4111-8111-111111111111"
    original_id = "22222222-2222-4222-8222-222222222222"

    class SparseLiveProvider:
        def __init__(self) -> None:
            self.recordings: list[str] = []

        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    sparse_id,
                    "Me So Horny",
                    "2 Live Crew",
                    268400,
                    1.0,
                    now,
                    False,
                    original_album_hint=False,
                ),
                MusicBrainzSearchHit(
                    original_id,
                    "Me So Horny",
                    "The 2 Live Crew",
                    265466,
                    0.93,
                    now,
                    False,
                    original_album_hint=True,
                ),
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            self.recordings.append(recording_id)
            if recording_id == sparse_id:
                return MusicBrainzRecording(
                    sparse_id,
                    "Me So Horny",
                    "2 Live Crew",
                    268400,
                    (
                        MusicBrainzRelease(
                            "33333333-3333-4333-8333-333333333333",
                            "Booty and the Beat",
                            "1996",
                            "US",
                            "Official",
                            "44444444-4444-4444-8444-444444444444",
                            "Booty and the Beat",
                            "1996",
                            ("Compilation",),
                            "Album",
                        ),
                    ),
                    now,
                    False,
                )
            return MusicBrainzRecording(
                original_id,
                "Me So Horny",
                "The 2 Live Crew",
                265466,
                (
                    MusicBrainzRelease(
                        _RELEASE_ID,
                        "As Clean as They Wanna Be",
                        "1989-06-15",
                        "US",
                        "Official",
                        _GROUP_ID,
                        "As Nasty as They Wanna Be",
                        None,
                        (),
                        "Album",
                    ),
                ),
                now,
                False,
            )

    class StructuredWebProvider:
        def __init__(self) -> None:
            self.searches: list[tuple[str, str]] = []

        def search_original_albums(
            self, *, title: str, artist: str, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            self.searches.append((title, artist))
            return (
                WikidataOriginalAlbumMatch(
                    "Q3303751",
                    "Me So Horny",
                    "2 Live Crew",
                    "Q4802938",
                    "As Nasty as They Wanna Be",
                    _GROUP_ID,
                    now,
                    False,
                    release_date="1989-02-07",
                    genre="Miami bass",
                    composer="Luther Campbell",
                    producer="Mr. Mixx",
                    publisher="Luke Records",
                    performer_album_verified=True,
                ),
            )

    provider = SparseLiveProvider()
    web = StructuredWebProvider()
    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=provider,
        original_album_web=web,
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    assert provider.recordings[0] == original_id
    assert web.searches == [("Me So Horny", "The 2 Live Crew")]
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=20)
        dossier = IdentificationReviewRepository(session).get_dossier(candidates[0].id)
    assert candidates[0].album == "As Nasty as They Wanna Be"
    assert candidates[0].provider_recording_id == original_id
    assert candidates[0].provider_release_id == _RELEASE_ID
    # v0.6.72: only the year is catalog-corroborated, so the written date keeps the year.
    assert candidates[0].original_release_date == "1989"
    assert candidates[0].genre == "Miami Bass"
    assert candidates[0].composer == "Luther Campbell"
    assert candidates[0].producer == "Mr. Mixx"
    assert candidates[0].publisher == "Luke Records"
    assert dossier is not None
    web_evidence = next(
        item for item in dossier.evidence if item.kind == "original_album_web_search"
    )
    assert web_evidence.supports
    assert "independently matches" in web_evidence.summary
    assert web_evidence.source_url == "https://www.wikidata.org/wiki/Q3303751"


def test_deep_research_exhausts_compilation_hit_before_accepting_phil_seymour_album(
    tmp_path: Path,
) -> None:
    """High text confidence is insufficient until original-album chronology is found."""

    now = datetime(2026, 8, 9, tzinfo=UTC)
    path = tmp_path / "Phil Seymour - Precious To Me.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "phil-deep.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=172.0)
    compilation_id = "37839fee-5650-425f-b7d7-f6ef80130bdf"
    original_id = "c8ab5183-0950-4638-a72a-f7e3d8fb1a05"

    class PreciousToMeProvider:
        def __init__(self) -> None:
            self.recordings: list[str] = []

        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    compilation_id,
                    "Precious to Me",
                    "Phil Seymour",
                    172000,
                    1.0,
                    now,
                    False,
                ),
                MusicBrainzSearchHit(
                    original_id,
                    "Precious to Me",
                    "Phil Seymour",
                    171160,
                    0.96,
                    now,
                    False,
                ),
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            self.recordings.append(recording_id)
            compilation = recording_id == compilation_id
            release = MusicBrainzRelease(
                (
                    "4719258d-b204-4846-a190-04a301207905"
                    if compilation
                    else "6da0f15a-0905-4c07-ac1c-13b0e4e71e16"
                ),
                "Wired for Sound: The 80's" if compilation else "Phil Seymour",
                "2013" if compilation else "1980",
                "AU" if compilation else "US",
                "Official",
                (
                    "929572b1-ff8b-486e-b2ad-c4d030315b11"
                    if compilation
                    else "da9dcedd-585a-41cd-9a1c-c5363fe2c972"
                ),
                "Wired for Sound: The 80's" if compilation else "Phil Seymour",
                "2013" if compilation else "1980",
                ("Compilation",) if compilation else (),
                "Album",
            )
            return MusicBrainzRecording(
                recording_id,
                "Precious to Me",
                "Phil Seymour",
                172000 if compilation else 171160,
                (release,),
                now,
                False,
            )

    class NoStructuredAlbumMatch:
        def search_original_albums(
            self, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            return ()

    provider = PreciousToMeProvider()
    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=provider,
        original_album_web=NoStructuredAlbumMatch(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    assert provider.recordings == [compilation_id, original_id]
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    assert candidates[0].album == "Phil Seymour"
    assert candidates[0].provider_recording_id == original_id
    assert "Wired for Sound: The 80's" not in {candidate.album for candidate in candidates}


def test_deep_research_relaxes_artist_query_until_patty_smyth_original_album_is_found(
    tmp_path: Path,
) -> None:
    """A high-scoring collection hit must not suppress the title-only original-album search."""

    now = datetime(2026, 8, 14, tzinfo=UTC)
    path = tmp_path / "Patty Smyth - The Warrior.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "warrior-deep.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=243.0)
    collection_recording_id = "11111111-1111-4111-8111-111111111111"
    original_recording_id = "22222222-2222-4222-8222-222222222222"

    class WarriorProvider:
        def __init__(self) -> None:
            self.searches: list[tuple[str, str | None]] = []
            self.recordings: list[str] = []

        def search_recordings(
            self, *, title: str, artist: str | None = None, **_kwargs: object
        ) -> tuple[MusicBrainzSearchHit, ...]:
            self.searches.append((title, artist))
            if artist is not None:
                return (
                    MusicBrainzSearchHit(
                        collection_recording_id,
                        "The Warrior",
                        "Patty Smyth",
                        243000,
                        1.0,
                        now,
                        False,
                    ),
                )
            return (
                MusicBrainzSearchHit(
                    original_recording_id,
                    "The Warrior",
                    "Scandal featuring Patty Smyth",
                    243000,
                    0.98,
                    now,
                    False,
                ),
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            self.recordings.append(recording_id)
            original = recording_id == original_recording_id
            return MusicBrainzRecording(
                recording_id,
                "The Warrior",
                "Scandal featuring Patty Smyth" if original else "Patty Smyth",
                243000,
                (
                    MusicBrainzRelease(
                        (
                            "33333333-3333-4333-8333-333333333333"
                            if original
                            else "44444444-4444-4444-8444-444444444444"
                        ),
                        "Warrior" if original else "Greatest Hits",
                        "1984" if original else "1998",
                        "US",
                        "Official",
                        (
                            "55555555-5555-4555-8555-555555555555"
                            if original
                            else "66666666-6666-4666-8666-666666666666"
                        ),
                        "Warrior" if original else "Greatest Hits",
                        "1984" if original else "1998",
                        () if original else ("Compilation",),
                        "Album",
                    ),
                ),
                now,
                False,
            )

    provider = WarriorProvider()
    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=provider,
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    assert ("The Warrior", "Patty Smyth") in provider.searches
    assert ("The Warrior", None) in provider.searches
    assert provider.recordings == [collection_recording_id, original_recording_id]
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    assert candidates[0].album == "Warrior"
    assert candidates[0].artist == "Scandal"
    assert "Greatest Hits" not in {candidate.album for candidate in candidates}


@pytest.mark.parametrize(
    ("album_title", "secondary_types"),
    [
        ("Only Known Collection", ("Compilation",)),
        ("Opaque Sessions", ("Interview",)),
        ("iTunes Originals: Rare Artist", ()),
        ("Live in Sample City '91", ()),
        ("Live at Example Hall", ()),
    ],
)
def test_deep_research_never_promotes_compilation_as_original_album_after_web_exhaustion(
    tmp_path: Path,
    album_title: str,
    secondary_types: tuple[str, ...],
) -> None:
    now = datetime(2026, 8, 9, tzinfo=UTC)
    path = tmp_path / "Rare Artist - Rare Track.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "fallback.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=180.0)
    recording_id = "99999999-9999-4999-8999-999999999999"
    release_id = "88888888-8888-4888-8888-888888888888"

    class CompilationOnlyProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    recording_id,
                    "Rare Track",
                    "Rare Artist",
                    180000,
                    1.0,
                    now,
                    False,
                ),
            )

        def recording(self, _recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            return MusicBrainzRecording(
                recording_id,
                "Rare Track",
                "Rare Artist",
                180000,
                (
                    MusicBrainzRelease(
                        release_id,
                        album_title,
                        "1998",
                        "US",
                        "Official",
                        "77777777-7777-4777-8777-777777777777",
                        album_title,
                        "1998",
                        secondary_types,
                        "Album",
                    ),
                ),
                now,
                False,
            )

    class CollectionOnlyStructuredWeb:
        def search_original_albums(
            self, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            return (
                WikidataOriginalAlbumMatch(
                    song_entity_id="Q123456",
                    title="Rare Track",
                    artist="Rare Artist",
                    album_entity_id="Q654321",
                    album="The Essential Rare Artist Collection",
                    performer_album_verified=True,
                    musicbrainz_release_group_id=None,
                    retrieved_at=now,
                    from_cache=False,
                    release_date="2005",
                ),
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=CompilationOnlyProvider(),
        original_album_web=CollectionOnlyStructuredWeb(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "unresolved"
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    assert candidates == []
    assert "without a sufficiently reliable match" in outcome.summary


def test_deep_research_uses_original_single_when_no_artist_album_exists(
    tmp_path: Path,
) -> None:
    """A genuine non-album single outranks later compilations and remains artwork-addressable."""

    now = datetime(2026, 8, 21, tzinfo=UTC)
    path = tmp_path / "Ray Charles - Hit The Road Jack.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "single.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=117.1)
    recording_id = "0b748c6c-95de-4404-acee-8376bf5a872b"
    mismatched_recording_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    single_release_id = "11111111-1111-4111-8111-111111111111"
    single_group_id = "22222222-2222-4222-8222-222222222222"

    class SingleReleaseProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    mismatched_recording_id,
                    "Hit the Road Jack",
                    "Ray Charles",
                    158500,
                    1.0,
                    now,
                    False,
                ),
                MusicBrainzSearchHit(
                    recording_id,
                    "Hit the Road Jack",
                    "Ray Charles",
                    117100,
                    0.60,
                    now,
                    False,
                ),
            )

        def recording(self, requested_id: str, **_kwargs: object) -> MusicBrainzRecording:
            if requested_id == mismatched_recording_id:
                return MusicBrainzRecording(
                    mismatched_recording_id,
                    "Hit the Road Jack",
                    "Ray Charles",
                    158500,
                    (
                        MusicBrainzRelease(
                            "8d204129-d04d-4636-b9c0-d20e94d3f9b5",
                            "Lil' Bit of Gold",
                            "1988",
                            "GB",
                            "Official",
                            "50438927-4c99-43d3-a004-47eedd5669c7",
                            "Lil' Bit of Gold",
                            "1988",
                            (),
                            "Album",
                            "Ray Charles",
                        ),
                    ),
                    now,
                    False,
                )
            return MusicBrainzRecording(
                recording_id,
                "Hit the Road Jack",
                "Ray Charles",
                117100,
                (
                    MusicBrainzRelease(
                        "33333333-3333-4333-8333-333333333333",
                        "True Genius",
                        "2021",
                        "US",
                        "Official",
                        "44444444-4444-4444-8444-444444444444",
                        "True Genius",
                        "2021",
                        ("Compilation",),
                        "Album",
                    ),
                    MusicBrainzRelease(
                        single_release_id,
                        "Hit the Road Jack / The Danger Zone",
                        "1961",
                        "US",
                        "Official",
                        single_group_id,
                        "Hit the Road Jack / The Danger Zone",
                        "1961",
                        (),
                        "Single",
                        "Ray Charles",
                    ),
                ),
                now,
                False,
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=SingleReleaseProvider(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    assert candidates[0].album == "Hit the Road Jack / The Danger Zone"
    assert candidates[0].provider_release_id == single_release_id
    assert candidates[0].release_group_id == single_group_id
    assert "True Genius" not in {candidate.album for candidate in candidates}


@pytest.mark.parametrize("primary_album_classified", [True, False])
def test_deep_research_requires_primary_album_classification_for_song_release_fallback(
    tmp_path: Path,
    primary_album_classified: bool,
) -> None:
    now = datetime(2026, 8, 21, tzinfo=UTC)
    path = tmp_path / "Ray Charles - Hit The Road Jack.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "fragmented.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=117.1)
    recording_id = "0b748c6c-95de-4404-acee-8376bf5a872b"
    original_group_id = "4d4c6070-b9b9-33c2-8650-98048ab6dfcd"

    class FragmentedReleaseProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    recording_id,
                    "Hit the Road Jack",
                    "Ray Charles",
                    117100,
                    1.0,
                    now,
                    False,
                ),
            )

        def recording(self, _recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            return MusicBrainzRecording(
                recording_id,
                "Hit the Road Jack",
                "Ray Charles",
                117100,
                (
                    MusicBrainzRelease(
                        "33333333-3333-4333-8333-333333333333",
                        "The Very Best of Ray Charles",
                        "1971",
                        "US",
                        "Official",
                        "44444444-4444-4444-8444-444444444444",
                        "The Very Best of Ray Charles",
                        "1971",
                        ("Compilation",),
                        "Album",
                    ),
                ),
                now,
                False,
            )

        def search_release_group_ids(
            self, *, artist: str, album: str, **_kwargs: object
        ) -> tuple[str, ...]:
            assert artist == "Ray Charles"
            assert album == "Hit the Road Jack"
            return (original_group_id,)

        def search_original_album_release_groups(
            self, *, artist: str, album: str, **_kwargs: object
        ) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
            if not primary_album_classified or album != "Hit the Road Jack":
                return ()
            return _original_album_classification(
                now=now,
                artist=artist,
                album=album,
                group_id=original_group_id,
                first_release_date="1961",
            )

    class OpaqueLaterCatalog:
        def search_original_albums(
            self, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            return (
                WikidataOriginalAlbumMatch(
                    song_entity_id="apple-track-1",
                    title="Hit the Road Jack",
                    artist="Ray Charles",
                    album_entity_id="apple-album-1",
                    album="Lil' Bit of Gold",
                    musicbrainz_release_group_id="50438927-4c99-43d3-a004-47eedd5669c7",
                    retrieved_at=now,
                    from_cache=False,
                    release_date="1988",
                    provider_key="itunes",
                    provider_name="Apple Music catalog",
                    provider_url="https://music.apple.com/album/example",
                ),
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=FragmentedReleaseProvider(),
        original_album_web=OpaqueLaterCatalog(),
        now=lambda: now,
    ).identify(path)

    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    if primary_album_classified:
        assert outcome.disposition == "review_required"
        assert candidates[0].album == "Hit the Road Jack"
        assert candidates[0].provider_release_id is None
        assert candidates[0].release_group_id == original_group_id
        assert "exact MusicBrainz artist-album classification" in candidates[0].query_summary
        assert "independent structured catalog evidence" not in candidates[0].query_summary
    else:
        assert outcome.disposition == "unresolved"
        assert "Hit the Road Jack" not in {candidate.album for candidate in candidates}
    assert "The Very Best" not in {candidate.album for candidate in candidates}


def test_touch_when_the_spirit_moves_you_prefers_self_titled_debut_over_complete_works(
    tmp_path: Path,
) -> None:
    """A provider's high-ranked retrospective must not displace Touch's 1980 debut."""

    now = datetime(2026, 8, 15, tzinfo=UTC)
    path = tmp_path / "Touch - When the Spirit Moves You.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "touch-spirit.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=237.0)
    recording_id = "aaaaaaaa-2222-4333-8444-555555555555"

    class TouchProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    recording_id,
                    "When the Spirit Moves You",
                    "Touch",
                    237000,
                    1.0,
                    now,
                    False,
                ),
            )

        def recording(self, _recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            return MusicBrainzRecording(
                recording_id,
                "When the Spirit Moves You",
                "Touch",
                237000,
                (
                    MusicBrainzRelease(
                        "bbbbbbbb-2222-4333-8444-555555555555",
                        "The Complete Works I & II",
                        "1998",
                        "GB",
                        "Official",
                        "cccccccc-2222-4333-8444-555555555555",
                        "The Complete Works I & II",
                        "1998",
                        (),
                        "Album",
                    ),
                    MusicBrainzRelease(
                        "dddddddd-2222-4333-8444-555555555555",
                        "Touch",
                        "1980",
                        "US",
                        "Official",
                        "eeeeeeee-2222-4333-8444-555555555555",
                        "Touch",
                        "1980",
                        (),
                        "Album",
                    ),
                ),
                now,
                False,
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=TouchProvider(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    assert candidates[0].album == "Touch"
    assert candidates[0].original_release_date == "1980"
    assert "Complete Works" not in {candidate.album for candidate in candidates}


def test_deep_research_uses_independent_album_catalog_over_opaque_compilation(
    tmp_path: Path,
) -> None:
    """Joe Jackson regression: a generic compilation cannot hide Night and Day."""

    now = datetime(2026, 8, 15, tzinfo=UTC)
    path = tmp_path / "Joe Jackson - Steppin' Out.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "joe-jackson.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=262.0)
    recording_id = "11111111-2222-4333-8444-555555555555"

    class CompilationRecordingProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    recording_id,
                    "Steppin' Out",
                    "Joe Jackson",
                    261866,
                    1.0,
                    now,
                    False,
                ),
            )

        def recording(self, _recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            return MusicBrainzRecording(
                recording_id,
                "Steppin' Out",
                "Joe Jackson",
                261866,
                (
                    MusicBrainzRelease(
                        "66666666-7777-4888-8999-aaaaaaaaaaaa",
                        "Modern Rock: Cutting Edge '80s",
                        "1982-06-25",
                        "US",
                        "Official",
                        "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff",
                        "Modern Rock: Cutting Edge '80s",
                        "1982-06-25",
                        (),
                        "Album",
                    ),
                ),
                now,
                False,
            )

        def search_original_album_release_groups(
            self, *, artist: str, album: str, **_kwargs: object
        ) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
            if artist != "Joe Jackson" or album != "Night and Day":
                return ()
            return (
                MusicBrainzReleaseGroupClassification(
                    release_group_id="cccccccc-dddd-4eee-8fff-000000000001",
                    title="Night and Day",
                    artist_credit="Joe Jackson",
                    first_release_date="1982-06-25",
                    primary_type="Album",
                    secondary_types=(),
                    retrieved_at=now,
                    from_cache=False,
                ),
            )

    class AppleAlbumCatalog:
        def search_original_albums(
            self, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            return (
                WikidataOriginalAlbumMatch(
                    song_entity_id="itunes-track-101",
                    title="Steppin' Out",
                    artist="Joe Jackson",
                    album_entity_id="itunes-collection-201",
                    album="Modern Rock: Cutting Edge '80s",
                    musicbrainz_release_group_id=None,
                    retrieved_at=now,
                    from_cache=False,
                    release_date="2013-01-01",
                    genre="Pop",
                    provider_key="itunes",
                    provider_name="Apple Music catalog",
                    provider_url="https://music.apple.com/us/album/modern-rock/201",
                ),
                WikidataOriginalAlbumMatch(
                    song_entity_id="itunes-track-102",
                    title="Steppin' Out",
                    artist="Joe Jackson",
                    album_entity_id="itunes-collection-202",
                    album="Night and Day",
                    musicbrainz_release_group_id=None,
                    retrieved_at=now,
                    from_cache=False,
                    release_date="1982-06-25",
                    genre="Pop",
                    provider_key="itunes",
                    provider_name="Apple Music catalog",
                    provider_url="https://music.apple.com/us/album/night-and-day/202",
                ),
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=CompilationRecordingProvider(),
        original_album_web=AppleAlbumCatalog(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
        dossier = IdentificationReviewRepository(session).get_dossier(candidates[0].id)
    assert candidates[0].album == "Night and Day"
    assert candidates[0].original_release_date == "1982-06-25"
    assert candidates[0].provider_release_id is None
    assert candidates[0].release_group_id == "cccccccc-dddd-4eee-8fff-000000000001"
    assert "original-album verification v18" in candidates[0].query_summary
    assert "precision-guards policy v1" in candidates[0].query_summary
    assert "exact MusicBrainz artist-album classification" in candidates[0].query_summary
    assert dossier is not None
    album_evidence = next(
        item for item in dossier.evidence if item.kind == "original_album_web_search"
    )
    assert album_evidence.source == "Apple Music catalog"
    assert album_evidence.source_url == "https://music.apple.com/us/album/night-and-day/202"


def test_deep_research_keeps_typed_artist_album_over_different_apple_collection(
    tmp_path: Path,
) -> None:
    """A contextual Apple collection cannot displace a typed MusicBrainz artist album."""

    now = datetime(2026, 9, 5, tzinfo=UTC)
    path = tmp_path / "Cyndi Lauper - True Colors.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "true-colors.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=226.0)

    class OriginalAlbumRecordingProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    _RECORDING_ID,
                    "True Colors",
                    "Cyndi Lauper",
                    226000,
                    1.0,
                    now,
                    False,
                ),
            )

        def recording(self, _recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            return MusicBrainzRecording(
                _RECORDING_ID,
                "True Colors",
                "Cyndi Lauper",
                226000,
                (
                    MusicBrainzRelease(
                        _RELEASE_ID,
                        "True Colors",
                        "1986-09-05",
                        "US",
                        "Official",
                        _GROUP_ID,
                        "True Colors",
                        "1986-09-05",
                        (),
                        "Album",
                        "Cyndi Lauper",
                    ),
                ),
                now,
                False,
            )

    class LaterCollectionCatalog:
        def search_original_albums(
            self, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            return (
                WikidataOriginalAlbumMatch(
                    "itunes-track-701",
                    "True Colors",
                    "Cyndi Lauper",
                    "itunes-collection-801",
                    "Let The Canary Sing",
                    None,
                    now,
                    False,
                    release_date="1986-08-25",
                    provider_key="itunes",
                    provider_name="Apple Music catalog",
                    provider_url="https://music.apple.com/us/album/true-colors/801",
                ),
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=OriginalAlbumRecordingProvider(),
        original_album_web=LaterCollectionCatalog(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    assert candidates[0].album == "True Colors"
    assert candidates[0].provider_release_id == _RELEASE_ID
    assert candidates[0].release_group_id == _GROUP_ID
    assert "Let The Canary Sing" not in {candidate.album for candidate in candidates}


@pytest.mark.parametrize("tagged_year", [None, 1981])
def test_deep_research_online_classification_rejects_generic_soundtrack_title(
    tmp_path: Path, tagged_year: int | None
) -> None:
    now = datetime(2026, 9, 5, tzinfo=UTC)
    path = tmp_path / "Earth, Wind & Fire - Let's Groove.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "waterboy.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=339.0)
    if tagged_year is not None:
        with session_factory() as session:
            InventoryRepository(session).mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title="Let's Groove",
                artist="Earth, Wind & Fire",
                album="Raise!",
                album_artist="Earth, Wind & Fire",
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                year=tagged_year,
                date=str(tagged_year),
                genre="Funk",
                artwork_count=1,
                duration_seconds=339.0,
                bitrate=192000,
                sample_rate=44100,
                channels=2,
            )
            session.commit()
    classifications: list[tuple[str, str]] = []

    class SoundtrackOnlyRecordingProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    _RECORDING_ID,
                    "Let's Groove",
                    "Earth, Wind & Fire",
                    339000,
                    1.0,
                    now,
                    False,
                ),
            )

        def recording(self, _recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            return MusicBrainzRecording(
                _RECORDING_ID,
                "Let's Groove",
                "Earth, Wind & Fire",
                339000,
                (
                    MusicBrainzRelease(
                        _RELEASE_ID,
                        "The Waterboy",
                        "1998",
                        "US",
                        "Official",
                        _GROUP_ID,
                        "The Waterboy",
                        "1998",
                        ("Soundtrack", "Compilation"),
                        "Album",
                        "Various Artists",
                    ),
                ),
                now,
                False,
            )

        def search_original_album_release_groups(
            self, *, artist: str, album: str, **_kwargs: object
        ) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
            classifications.append((artist, album))
            return ()

    class SoundtrackCatalog:
        def search_original_albums(
            self, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            return (
                WikidataOriginalAlbumMatch(
                    "itunes-track-waterboy",
                    "Let's Groove",
                    "Earth, Wind & Fire",
                    "itunes-collection-waterboy",
                    "The Waterboy",
                    None,
                    now,
                    False,
                    release_date="1998",
                    provider_key="itunes",
                    provider_name="Apple Music catalog",
                    provider_url="https://music.apple.com/album/the-waterboy",
                ),
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=SoundtrackOnlyRecordingProvider(),
        original_album_web=SoundtrackCatalog(),
        now=lambda: now,
    ).identify(path)

    # The soundtrack is never accepted as the act's own album.
    assert classifications == [("Earth, Wind & Fire", "The Waterboy")]
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    if tagged_year is not None:
        # The file dates the song 17 years before the soundtrack that licensed it.
        assert outcome.disposition == "unresolved"
        assert not candidates
    else:
        # Nothing dates it earlier: by user policy (0.7.8) the soundtrack is the song's original
        # release, proposed for review as a Various Artists album and never automatic.
        assert outcome.disposition == "review_required"
        assert [(c.album, c.album_artist) for c in candidates] == [
            ("The Waterboy", "Various Artists")
        ]
        assert VA_ORIGINAL_MARKER in candidates[0].query_summary
        assert not _full_auto_candidate_has_canonical_original_release(
            candidates[0], current_album=None, current_album_artist=None, current_date=None
        )


def test_deep_research_preserves_exact_recording_soundtrack_debut_before_later_artist_album(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 9, 7, tzinfo=UTC)
    path = tmp_path / "Filter & The Crystal Method - (Can't You) Trip Like I Do.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "spawn-debut.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=263.0)
    with session_factory() as session:
        InventoryRepository(session).mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="(Can't You) Trip Like I Do",
            artist="Filter & The Crystal Method",
            album="Vegas",
            album_artist="Filter & The Crystal Method",
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=1997,
            date="1997",
            genre="Soundtrack",
            artwork_count=1,
            duration_seconds=263.0,
            bitrate=192000,
            sample_rate=44100,
            channels=2,
        )
        session.commit()

    class SpawnRecordingProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    _RECORDING_ID,
                    "(Can't You) Trip Like I Do",
                    "Filter & The Crystal Method",
                    263000,
                    1.0,
                    now,
                    False,
                ),
            )

        def recording(self, _recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            return MusicBrainzRecording(
                _RECORDING_ID,
                "(Can't You) Trip Like I Do",
                "Filter & The Crystal Method",
                263000,
                (
                    MusicBrainzRelease(
                        "30000000-0000-4000-8000-000000000001",
                        "Spawn: The Album",
                        "1997-07-29",
                        "US",
                        "Official",
                        "30000000-0000-4000-8000-000000000002",
                        "Spawn: The Album",
                        "1997-07-29",
                        ("Soundtrack", "Compilation"),
                        "Album",
                        "Various Artists",
                    ),
                    MusicBrainzRelease(
                        "30000000-0000-4000-8000-000000000003",
                        "Vegas",
                        "1997-08-26",
                        "US",
                        "Official",
                        "30000000-0000-4000-8000-000000000004",
                        "Vegas",
                        "1997-08-26",
                        (),
                        "Album",
                        "Filter & The Crystal Method",
                    ),
                ),
                now,
                False,
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=SpawnRecordingProvider(),
        now=lambda: now,
    ).identify(path)

    # User policy (0.7.8): a song that debuted on a soundtrack takes the first
    # artist album that later carried it. Only the more precise Vegas date needs Review.
    assert outcome.disposition == "review_required"
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        candidates = review.list_current_candidates(path, limit=10)
        item = review.get_queue_item(path)
    assert item is not None and item.current_date == "1997"
    assert item.proposed_date == "1997-08-26"
    assert {candidate.album for candidate in candidates} <= {"Vegas"}
    for candidate in candidates:
        assert SOUNDTRACK_DEBUT_MARKER in candidate.query_summary
        assert not _full_auto_candidate_has_canonical_original_release(
            candidate,
            current_album="Spawn: The Album",
            current_album_artist=None,
            current_date="1997",
        )


@pytest.mark.parametrize("other_recording", [False, True])
@pytest.mark.parametrize("reverse_releases", [False, True])
def test_soundtrack_conflict_does_not_veto_an_earlier_studio_proposal(
    tmp_path: Path, other_recording: bool, reverse_releases: bool
) -> None:
    """A later reissue/alternative cannot erase an unconflicted original release."""

    now = datetime(2026, 9, 13, tzinfo=UTC)
    path = tmp_path / "Example Artist - Example Song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "soundtrack-scope.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=192.0)
    original = MusicBrainzRelease(
        _RELEASE_ID,
        "Studio Debut",
        "2001-11-16",
        "US",
        "Official",
        _GROUP_ID,
        "Studio Debut",
        "2001-11-16",
        (),
        "Album",
        "Example Artist",
    )
    soundtrack = replace(
        original,
        release_id="30000000-0000-4000-8000-000000000001",
        release_group_id="30000000-0000-4000-8000-000000000002",
        title="Film Soundtrack",
        release_group_title="Film Soundtrack",
        date="2003-10-08",
        release_group_first_release_date="2003-10-08",
        secondary_types=("Soundtrack", "Compilation"),
        artist_credit="Various Artists",
    )
    later = replace(
        original,
        release_id="30000000-0000-4000-8000-000000000003",
        release_group_id="30000000-0000-4000-8000-000000000004",
        title="Later Album",
        release_group_title="Later Album",
        date="2006-03-31",
        release_group_first_release_date="2006-03-31",
    )
    linked = (soundtrack, later) if other_recording else (original, soundtrack, later)
    if reverse_releases:
        linked = tuple(reversed(linked))
    recording = MusicBrainzRecording(
        _RECORDING_ID, "Example Song", "Example Artist", 192000, linked, now, False
    )
    recordings = {recording.recording_id: recording}
    if other_recording:
        independent = replace(
            recording,
            recording_id="40000000-0000-4000-8000-000000000001",
            releases=(original,),
        )
        recordings[independent.recording_id] = independent

    class Provider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return tuple(
                MusicBrainzSearchHit(
                    item.recording_id,
                    item.title,
                    item.artist_credit,
                    item.duration_ms,
                    1.0,
                    now,
                    False,
                )
                for item in recordings.values()
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            return recordings[recording_id]

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=Provider(),
        # Keep both synthetic alternatives in the dossier; production's adaptive
        # early-exit budget is a separate behavior from proposal-scoped chronology.
        high_confidence_threshold=1.0,
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    assert "soundtrack album predates" not in outcome.summary
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    assert candidates
    assert {item.album for item in candidates} == {"Studio Debut"}
    assert {item.provider_release_id for item in candidates} == {_RELEASE_ID}
    assert [item.rank for item in candidates] == list(range(1, len(candidates) + 1))


@pytest.mark.parametrize(
    ("binding", "held"),
    [
        ("exact_release", True),
        ("group_only", True),
        ("unbound_release", True),
        ("different_release_same_group", False),
        ("different_group", False),
        ("different_recording", False),
        ("duration_conflict", False),
        ("weak_identity", False),
    ],
)
def test_soundtrack_hold_requires_the_proposed_recording_and_release_binding(
    tmp_path: Path, binding: str, held: bool
) -> None:
    now = datetime(2026, 9, 13, tzinfo=UTC)
    path = tmp_path / "Example Artist - Song Album.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "bound-hold.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=180.0)
    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None
    recording, release, _match = _corroboration_fixture("itunes", _GROUP_ID)
    soundtrack = replace(
        release,
        release_id="30000000-0000-4000-8000-000000000001",
        release_group_id="30000000-0000-4000-8000-000000000002",
        title="Film Soundtrack",
        release_group_title="Film Soundtrack",
        date="1980",
        release_group_first_release_date="1980",
        secondary_types=("Soundtrack",),
        artist_credit="Various Artists",
    )
    recording = replace(recording, releases=(release, soundtrack))
    proposal = CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=_RECORDING_ID,
        provider_release_id=_RELEASE_ID,
        release_group_id=_GROUP_ID,
        title=recording.title,
        artist=recording.artist_credit,
        album=release.title,
        release_date=release.date,
        original_release_date=release.release_group_first_release_date,
        edition=None,
        source_url=None,
        confidence_score=0.99,
        rank=1,
        query_summary="Synthetic exact recording/release chronology",
        retrieved_at=now,
    )
    if binding in {"group_only", "unbound_release", "different_group"}:
        proposal = replace(proposal, provider_release_id=None)
    if binding == "unbound_release":
        proposal = replace(proposal, release_group_id=None)
    if binding == "different_release_same_group":
        proposal = replace(proposal, provider_release_id="30000000-0000-4000-8000-000000000003")
    if binding == "different_group":
        proposal = replace(proposal, release_group_id="30000000-0000-4000-8000-000000000004")
    if binding == "different_recording":
        proposal = replace(proposal, provider_recording_id="40000000-0000-4000-8000-000000000001")
    if binding == "duration_conflict":
        recording = replace(recording, duration_ms=400000)
    hit = MusicBrainzSearchHit(
        recording.recording_id,
        recording.title,
        recording.artist_credit,
        recording.duration_ms,
        1.0,
        now,
        False,
    )
    assert (
        _has_current_soundtrack_debut_conflict(
            inventory,
            [
                (
                    recording,
                    TrackCue(recording.title, recording.artist_credit, "filename"),
                    hit,
                    0.89 if binding == "weak_identity" else 0.99,
                )
            ],
            proposal=proposal,
        )
        is held
    )


def test_deep_research_retains_exact_fingerprint_album_over_later_catalog_collection(
    tmp_path: Path,
) -> None:
    """Replacement research cannot hide stronger evidence for the exact current audio."""

    now = datetime(2026, 9, 5, tzinfo=UTC)
    path = tmp_path / "Cyndi Lauper - Girls Just Want to Have Fun.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "girls.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=238.0)
    with session_factory() as session:
        inventory_repository = InventoryRepository(session)
        inventory_repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Girls Just Want to Have Fun",
            artist="Cyndi Lauper",
            album="Best of Formel Eins: Die Kulthits",
            album_artist="Cyndi Lauper",
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date="2002",
            genre=None,
            artwork_count=1,
            duration_seconds=238.0,
            bitrate=192000,
            sample_rate=44100,
            channels=2,
        )
        inventory = inventory_repository.get_by_path(path)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        historical_run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="acoustid-history",
            scoring_policy_version="original-release-history",
            now=now,
        )
        IdentificationReviewRepository(session).replace_candidates(
            path,
            (
                CandidateProposal(
                    provider="acoustid+musicbrainz",
                    provider_recording_id="0e5f1add-c943-49a0-b824-169e7f7b82da",
                    provider_release_id="71771ad3-6164-42e4-81df-269d6bde3967",
                    title="Girls Just Want to Have Fun",
                    artist="Cyndi Lauper",
                    album="She's So Unusual",
                    release_group_id="46d415e9-39b7-3978-9e3d-d9d8a32c6751",
                    release_date="1983",
                    original_release_date="1983-10-14",
                    edition=None,
                    source_url=(
                        "https://musicbrainz.org/release/71771ad3-6164-42e4-81df-269d6bde3967"
                    ),
                    confidence_score=0.978,
                    recording_confidence_score=0.978,
                    release_confidence_score=0.49,
                    rank=1,
                    query_summary=(
                        "Exact AcoustID and MusicBrainz recording/release evidence, canonical "
                        "primary Album release context (original-album verification v18; "
                        "precision-guards policy v1"
                        ")."
                    ),
                    retrieved_at=now,
                ),
            ),
            identification_run_id=historical_run.id,
        )
        work.finish_identification_run(
            historical_run.id,
            status="completed",
            final_disposition="review_required",
            summary="Historical exact-fingerprint identification completed.",
            now=now,
        )
        session.commit()
    with session_factory() as session:
        retained = IdentificationReviewRepository(session).list_exact_source_snapshot_candidates(
            path, limit=10
        )
    assert [candidate.album for candidate in retained] == ["She's So Unusual"]
    legacy = replace(
        retained[0],
        query_summary="Legacy exact fingerprint without current original-album proof.",
    )
    assert _retained_exact_fingerprint_proposals(inventory, [legacy]) == ()
    old_policy = replace(
        retained[0],
        query_summary="original-album verification v14; canonical primary Album release context",
    )
    assert _retained_exact_fingerprint_proposals(inventory, [old_policy]) == ()
    assert _retained_exact_fingerprint_proposals(inventory, retained)

    class SparseRecordingProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    _RECORDING_ID,
                    "Girls Just Want to Have Fun",
                    "Cyndi Lauper",
                    238000,
                    1.0,
                    now,
                    False,
                ),
            )

        def recording(self, _recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            return MusicBrainzRecording(
                _RECORDING_ID,
                "Girls Just Want to Have Fun",
                "Cyndi Lauper",
                238000,
                (),
                now,
                False,
            )

    class LaterCollectionCatalog:
        def search_original_albums(
            self, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            return (
                WikidataOriginalAlbumMatch(
                    "itunes-track-901",
                    "Girls Just Want to Have Fun",
                    "Cyndi Lauper",
                    "itunes-collection-902",
                    "Let The Canary Sing",
                    None,
                    now,
                    False,
                    release_date="1983-09-06",
                    provider_key="itunes",
                    provider_name="Apple Music catalog",
                    provider_url="https://music.apple.com/us/album/canary/902",
                ),
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=SparseRecordingProvider(),
        original_album_web=LaterCollectionCatalog(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    with session_factory() as session:
        repository = IdentificationReviewRepository(session)
        candidates = repository.list_current_candidates(path, limit=10)
        dossier = repository.get_dossier(candidates[0].id)
    assert candidates[0].album == "She's So Unusual"
    assert candidates[0].provider == "acoustid+musicbrainz"
    assert candidates[0].release_group_id == "46d415e9-39b7-3978-9e3d-d9d8a32c6751"
    assert "original-album verification v18" in candidates[0].query_summary
    assert "precision-guards policy v1" in candidates[0].query_summary
    assert dossier is not None
    assert any(item.kind == "exact_fingerprint_original_release" for item in dossier.evidence)


def test_research_cues_adds_variant_and_title_only_fallbacks(tmp_path: Path) -> None:
    now = datetime(2026, 8, 7, tzinfo=UTC)
    path = tmp_path / "01 - Artist - Song (Radio Edit).mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=1, modified_time_ns=2, status="ok"
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=180,
            generated_at=now,
        )
        session.commit()
        current = repository.get_by_path(path)
    assert current is not None
    cues = research_cues(current)
    assert (cues[0].artist, cues[0].title) == ("Artist", "Song (Radio Edit)")
    assert any(cue.title == "Song" and cue.artist == "Artist" for cue in cues)
    assert any(cue.title == "Song (Radio Edit)" and cue.artist is None for cue in cues)


def test_research_cues_prioritize_numbered_album_rip_identity_over_stale_tags(
    tmp_path: Path,
) -> None:
    path = tmp_path / "Black Sabbath - Heaven And Hell - 08 Lonely Is The World.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        repository = InventoryRepository(session)
        repository.upsert_discovered_file(path=path, size_bytes=1, modified_time_ns=2, status="ok")
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Heaven And Hell",
            artist="Hans Reffert & Werner Goos",
            album="I Can't Stop the Voices in My Head",
            album_artist=None,
            track_number=8,
            track_total=8,
            disc_number=1,
            disc_total=1,
            year=2014,
            date="2014",
            genre=None,
            artwork_count=1,
            duration_seconds=347.0,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        session.commit()
        current = repository.get_by_path(path)

    assert current is not None
    cues = research_cues(current)
    assert cues[0] == TrackCue("Lonely Is The World", "Black Sabbath", "filename")
    assert all(cue.artist != "Hans Reffert & Werner Goos" for cue in cues)


def test_research_cues_treats_parenthesized_year_as_an_unreliable_hint(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 9, tzinfo=UTC)
    path = tmp_path / "Semisonic - Closing Time (1988).mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=276)
    with session_factory() as session:
        current = InventoryRepository(session).get_by_path(path)
    assert current is not None

    cues = research_cues(current)

    assert any(
        cue == TrackCue("Closing Time", "Semisonic", "filename without variant suffix")
        for cue in cues
    )
    assert any(cue.title == "Closing Time" and cue.artist is None for cue in cues)


def test_deep_research_uses_resolved_artist_for_misattributed_filename_album_lookup(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 9, tzinfo=UTC)
    path = tmp_path / "Ten Years After - Bullfrog.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=435)
    recording_id = "bbbbbbbb-1111-4111-8111-111111111111"

    class MisattributedProvider:
        def search_recordings(
            self, *, title: str, artist: str | None = None, **_kwargs: object
        ) -> tuple[MusicBrainzSearchHit, ...]:
            if artist is not None or title.casefold() != "bullfrog":
                return ()
            return (
                MusicBrainzSearchHit(
                    recording_id=recording_id,
                    title="Bullfrog",
                    artist_credit="Green Bullfrog",
                    duration_ms=435000,
                    score=0.99,
                    retrieved_at=now,
                    from_cache=False,
                ),
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            return MusicBrainzRecording(
                recording_id=recording_id,
                title="Bullfrog",
                artist_credit="Green Bullfrog",
                duration_ms=435000,
                releases=(),
                retrieved_at=now,
                from_cache=False,
            )

        def search_original_album_release_groups(
            self, *, artist: str, album: str, **_kwargs: object
        ) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
            return _original_album_classification(
                now=now,
                artist=artist,
                album=album,
                first_release_date="1971-03",
            )

    class ResolvedAlbumProvider:
        def __init__(self) -> None:
            self.searches: list[tuple[str, str]] = []

        def search_original_albums(
            self, *, title: str, artist: str, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            self.searches.append((title, artist))
            return (
                WikidataOriginalAlbumMatch(
                    "Q-green-bullfrog-song",
                    "Bullfrog",
                    "Green Bullfrog",
                    "Q-green-bullfrog-album",
                    "Green Bullfrog",
                    None,
                    now,
                    False,
                    release_date="1971-03",
                    performer_album_verified=True,
                    composer="Derek Lawrence",
                    producer="Derek Lawrence",
                ),
            )

    web = ResolvedAlbumProvider()
    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=MisattributedProvider(),
        original_album_web=web,
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    assert web.searches == [
        ("Bullfrog", "Ten Years After"),
        ("Bullfrog", "Green Bullfrog"),
    ]
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
        dossier = IdentificationReviewRepository(session).get_dossier(candidates[0].id)
    assert (candidates[0].artist, candidates[0].album, candidates[0].original_release_date) == (
        "Green Bullfrog",
        "Green Bullfrog",
        "1971-03",
    )
    assert dossier is not None
    conflict = next(item for item in dossier.evidence if item.kind == "artist_identity_conflict")
    assert not conflict.supports
    assert "human review" in conflict.summary


def test_deep_research_ignores_wrong_filename_year_and_prefers_semisonic_original_album(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 9, tzinfo=UTC)
    path = tmp_path / "Semisonic - Closing Time (1988).mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=276)
    recording_id = "cccccccc-1111-4111-8111-111111111111"

    class SemisonicProvider:
        def search_recordings(
            self, *, title: str, artist: str | None = None, **_kwargs: object
        ) -> tuple[MusicBrainzSearchHit, ...]:
            if title != "Closing Time":
                return ()
            return (
                MusicBrainzSearchHit(
                    recording_id,
                    "Closing Time",
                    "Semisonic",
                    276000,
                    0.99,
                    now,
                    False,
                ),
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            compilation = MusicBrainzRelease(
                "dddddddd-1111-4111-8111-111111111111",
                "90s Rock Anthems",
                "2010",
                "US",
                "Official",
                "eeeeeeee-1111-4111-8111-111111111111",
                "90s Rock Anthems",
                "2010",
                ("Compilation",),
                "Album",
            )
            original = MusicBrainzRelease(
                "ffffffff-1111-4111-8111-111111111111",
                "Feeling Strangely Fine",
                "1998-03-24",
                "US",
                "Official",
                "aaaaaaaa-1111-4111-8111-111111111112",
                "Feeling Strangely Fine",
                "1998-03-24",
                (),
                "Album",
            )
            return MusicBrainzRecording(
                recording_id,
                "Closing Time",
                "Semisonic",
                276000,
                (compilation, original),
                now,
                False,
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=SemisonicProvider(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    assert candidates[0].album == "Feeling Strangely Fine"
    # v0.6.72: no catalog corroborates the day, so the written date keeps the year.
    assert candidates[0].original_release_date == "1998"


def test_deep_research_exhaustion_keeps_filename_only_identity_unresolved_without_album(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 7, tzinfo=UTC)
    path = tmp_path / "Unknown Artist - Unknown Song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now)

    class NoMatchProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return ()

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            raise AssertionError(recording_id)

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=NoMatchProvider(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "unresolved"
    assert outcome.candidate_count == 0
    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
        attempts = session.scalars(select(ProviderLookupAttemptModel)).all()
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
        queue = IdentificationReviewRepository(session).list_queue(limit=10, offset=0)
    assert inventory is not None and inventory.provider_lookup_state == "no_match"
    assert "without a sufficiently reliable match" in inventory.unresolved_reason
    assert {attempt.status for attempt in attempts} == {"no_match"}
    assert candidates == []
    assert queue == []


def test_deep_research_exact_filename_album_match_creates_a_real_review_proposal(
    tmp_path: Path,
) -> None:
    """A catalog-backed filename identity cannot appear Ready with zero proposals."""

    now = datetime(2026, 8, 16, tzinfo=UTC)
    path = tmp_path / "Lady Gaga - The Dead Dance.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "dead-dance.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=228.0)

    class NoRecordingMatchProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return ()

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            raise AssertionError(recording_id)

        def search_original_album_release_groups(
            self, *, artist: str, album: str, **_kwargs: object
        ) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
            return _original_album_classification(
                now=now,
                artist=artist,
                album=album,
                first_release_date="2025-09-01",
            )

    class ExactAlbumProvider:
        def search_original_albums(
            self, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            return (
                WikidataOriginalAlbumMatch(
                    "itunes-track-501",
                    "The Dead Dance",
                    "Lady Gaga",
                    "itunes-collection-601",
                    "MAYHEM",
                    None,
                    now,
                    False,
                    release_date="2025-09-01",
                    genre="Pop",
                    provider_key="itunes",
                    provider_name="Apple Music catalog",
                    provider_url="https://music.apple.com/us/album/mayhem/601",
                ),
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=NoRecordingMatchProvider(),
        original_album_web=ExactAlbumProvider(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    assert outcome.candidate_count == 1
    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
        queue = IdentificationReviewRepository(session).list_queue(limit=10, offset=0)
    assert inventory is not None
    assert inventory.identification_state == "identified"
    assert inventory.review_state == "required"
    assert inventory.candidate_count == 1
    assert len(queue) == 1
    assert queue[0].proposed_album == "MAYHEM"
    assert queue[0].proposed_date == "2025-09-01"


def test_complete_musicbrainz_outage_keeps_two_catalog_studio_proposal(tmp_path: Path) -> None:
    now = datetime(2026, 9, 11, tzinfo=UTC)
    path = tmp_path / "Example Artist - Example Song.mp3"
    factory = create_session_factory(create_database(tmp_path / "catalog-only.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=now, duration=201.0)

    class OfflineMusicBrainz:
        def search_recordings(self, **kwargs):
            raise ProviderHttpError("offline", status=503, retryable=True)

        def search_original_album_release_groups(self, **kwargs):
            raise ProviderHttpError("offline", status=503, retryable=True)

    class Catalogs:
        def search_original_albums(self, **kwargs):
            wiki = WikidataOriginalAlbumMatch(
                "Q1",
                "Example Song",
                "Example Artist",
                "Q2",
                "First Album",
                None,
                now,
                False,
                release_date="1984-01-01",
                album_kind="studio",
                performer_album_verified=True,
            )
            return (
                wiki,
                replace(
                    wiki,
                    provider_key="itunes",
                    song_entity_id="itunes-track-1",
                    album_entity_id="itunes-collection-2",
                    duration_ms=201000,
                    collection_verified=True,
                ),
            )

    # The outage waits (up to 180 s) are simulated; a real sleep outlasted the test timeout.
    sleeps: list[float] = []
    outcome = DeepResearchService(
        session_factory=factory,
        musicbrainz=OfflineMusicBrainz(),
        original_album_web=Catalogs(),
        now=lambda: now,
        sleep=sleeps.append,
    ).identify(path)
    assert sleeps
    assert outcome.candidate_count == 1
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    assert candidates[0].provider == "independent-original-album"
    assert candidates[0].album == "First Album"


def test_catalog_result_survives_musicbrainz_circuit_outage_without_inventing_original_proof(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 9, 9, tzinfo=UTC)
    path = tmp_path / "Example Artist - Example Song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "independent.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=201.0)

    class RecoveringMusicBrainz:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    _RECORDING_ID,
                    "Example Song",
                    "Example Artist",
                    201000,
                    1.0,
                    now,
                    False,
                ),
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            assert recording_id == _RECORDING_ID
            return MusicBrainzRecording(
                _RECORDING_ID,
                "Example Song",
                "Example Artist",
                201000,
                (),
                now,
                False,
            )

        def search_original_album_release_groups(
            self, **_kwargs: object
        ) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
            raise ProviderHttpError(
                "shared temporary cooldown",
                status=None,
                retryable=True,
                failure_kind="circuit_breaker",
            )

    class ExactAppleAlbum:
        def search_original_albums(
            self, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            return (
                WikidataOriginalAlbumMatch(
                    "itunes-track-1",
                    "Example Song",
                    "Example Artist",
                    "itunes-album-1",
                    "Original Example Album",
                    None,
                    now,
                    False,
                    release_date="1984-05-06",
                    genre="Rock",
                    provider_key="itunes",
                    provider_name="Apple Music catalog",
                    provider_url="https://music.apple.com/us/album/original-example/1",
                ),
            )

    # The circuit-breaker waits (up to 180 s) are simulated; a real sleep outlasted the timeout.
    sleeps: list[float] = []
    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=RecoveringMusicBrainz(),
        original_album_web=ExactAppleAlbum(),
        now=lambda: now,
        sleep=sleeps.append,
    ).identify(path)

    assert sleeps
    assert outcome.disposition == "review_required"
    assert outcome.candidate_count == 1
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
        attempts = session.scalars(select(ProviderLookupAttemptModel)).all()
    assert candidates[0].album == "Original Example Album"
    assert "independent structured catalog evidence" in candidates[0].query_summary
    assert "original tracklist membership unverified" in candidates[0].query_summary
    assert any(
        attempt.status == "failed_retryable" and str(attempt.error).endswith("[circuit_breaker]")
        for attempt in attempts
    )


def test_deep_research_filename_fallback_uses_duration_and_web_album_metadata(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 10, tzinfo=UTC)
    path = tmp_path / "Example Artist - Example Song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "fallback-web.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=201.0)
    recording_id = "12341234-1234-4234-8234-123412341234"

    class SearchOnlyProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    recording_id,
                    "Example Song",
                    "Example Artist",
                    200000,
                    0.99,
                    now,
                    False,
                ),
            )

        def recording(self, _recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            raise ProviderResponseError("synthetic invalid recording dossier")

        def search_original_album_release_groups(
            self, *, artist: str, album: str, **_kwargs: object
        ) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
            return _original_album_classification(
                now=now,
                artist=artist,
                album=album,
                first_release_date="1984-05-06",
            )

    class FilenameAlbumProvider:
        def __init__(self) -> None:
            self.searches: list[tuple[str, str]] = []

        def search_original_albums(
            self, *, title: str, artist: str, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            self.searches.append((title, artist))
            return (
                WikidataOriginalAlbumMatch(
                    "Q111",
                    "Example Song",
                    "Example Artist",
                    "Q222",
                    "Original Example Album",
                    None,
                    now,
                    False,
                    release_date="1984-05-06",
                    genre="Rock",
                    composer="Example Composer",
                    producer="Example Producer",
                    publisher="Example Records",
                    performer_album_verified=True,
                ),
            )

    web = FilenameAlbumProvider()
    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=SearchOnlyProvider(),
        original_album_web=web,
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    assert "duration-supported filename" in outcome.summary.casefold()
    assert web.searches == [("Example Song", "Example Artist")]
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
        dossier = IdentificationReviewRepository(session).get_dossier(candidates[0].id)
        queue = IdentificationReviewRepository(session).list_queue(limit=10, offset=0)
    candidate = candidates[0]
    assert candidate.provider == "Filename + duration · Deep Research fallback"
    assert candidate.album == "Original Example Album"
    assert candidate.original_release_date == "1984-05-06"
    assert candidate.genre == "Rock"
    assert candidate.composer == "Example Composer"
    assert candidate.producer == "Example Producer"
    assert candidate.publisher == "Example Records"
    assert 0.55 <= candidate.confidence_score < 0.80
    assert len(queue) == 1 and queue[0].provider == ("Filename + duration · Deep Research fallback")
    assert dossier is not None
    duration = next(item for item in dossier.evidence if item.kind == "duration_integrity")
    assert duration.supports
    assert "Local duration 201.0 s; reference 200.0 s" in duration.summary
    identity = next(item for item in dossier.evidence if item.kind == "filename_only_identity")
    assert "last-resort" in identity.summary


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("offline", "provider_unavailable"),
        ("both", "provider_unavailable"),
        ("refresh", "fingerprint_refresh"),
        ("exhausted", None),
        ("transport", "network_failure"),
        ("other_error", None),
    ],
)
def test_saved_research_deferral_survives_rewording_and_ignores_quoted_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, expected: str | None
) -> None:
    from beatneat.application.fingerprint_identity_check import IdentityCheck
    from beatneat.automation.research_completion import deferred_research_audit

    now = datetime(2026, 8, 7, tzinfo=UTC)
    path = tmp_path / "Artist - Song.mp3"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=now)

    class Provider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            if case in {"offline", "both"}:
                raise ProviderHttpError("offline", status=None, retryable=True)
            return ()

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            raise AssertionError(recording_id)

    service = DeepResearchService(session_factory=factory, musicbrainz=Provider(), now=lambda: now)
    if case in {"transport", "other_error"}:
        error = (
            ConnectionResetError("Interrupted.")
            if case == "transport"
            else ValueError("Malformed field named IncompleteRead")
        )

        def failed(*_args: object) -> None:
            raise error

        monkeypatch.setattr(service, "_fingerprint_identity_check", failed)
        with pytest.raises(type(error)):
            service.identify(path)
    else:
        if case in {"refresh", "both"}:
            monkeypatch.setattr(
                service, "_fingerprint_identity_check", lambda *_: IdentityCheck(refresh="Mismatch")
            )
        service.identify(path)

    # Emulate a translated or truncated summary, or a diagnostic quoting an unrelated error.
    with factory.begin() as session:
        run = session.scalars(select(IdentificationRunModel)).one()
        if case == "both":
            assert run.summary_kind == "provider_unavailable_refresh"
        run.summary = "Done." if expected else "IncompleteRead: provider is temporarily unavailable"
    audit = deferred_research_audit(factory)
    assert [item["reason"] for item in audit["items"]] == ([expected] if expected else [])


def test_deep_research_records_retryable_search_failures_without_crashing(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 7, tzinfo=UTC)
    path = tmp_path / "Artist - Song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now)

    class OfflineProvider:
        def __init__(self) -> None:
            self.search_count = 0

        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            self.search_count += 1
            raise ProviderHttpError("offline", status=None, retryable=True)

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            raise AssertionError(recording_id)

    provider = OfflineProvider()
    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=provider,
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "unresolved"
    with session_factory() as session:
        attempts = session.scalars(select(ProviderLookupAttemptModel)).all()
    assert provider.search_count == 1
    assert attempts and {attempt.status for attempt in attempts} == {"failed_retryable"}


def test_deep_research_prefers_independently_resolved_filename_artist_over_same_title_conflict(
    tmp_path: Path,
) -> None:
    """A same-title, same-duration provider hit must not silently replace an explicit artist."""

    now = datetime(2026, 8, 25, tzinfo=UTC)
    path = tmp_path / "Local Artist - Shared Title.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=181.0)
    wrong_recording_id = "99999999-9999-4999-8999-999999999999"

    class SameTitleWrongArtistProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    wrong_recording_id,
                    "Shared Title",
                    "Other Artist",
                    181_000,
                    1.0,
                    now,
                    False,
                ),
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            assert recording_id == wrong_recording_id
            return MusicBrainzRecording(
                recording_id,
                "Shared Title",
                "Other Artist",
                181_000,
                (
                    MusicBrainzRelease(
                        "99999999-9999-4999-8999-111111111111",
                        "Other Original Album",
                        "1984",
                        "US",
                        "Official",
                        "99999999-9999-4999-8999-222222222222",
                        "Other Original Album",
                        "1984",
                        (),
                        "Album",
                    ),
                ),
                now,
                False,
            )

        def search_original_album_release_groups(
            self, *, artist: str, album: str, **_kwargs: object
        ) -> tuple[MusicBrainzReleaseGroupClassification, ...]:
            return _original_album_classification(now=now, artist=artist, album=album)

    class IndependentAlbumProvider:
        def search_original_albums(
            self, *, title: str, artist: str, **_kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            album = "Local Original Album" if artist == "Local Artist" else "Other Original Album"
            entity = "Q-local" if artist == "Local Artist" else "Q-other"
            return (
                WikidataOriginalAlbumMatch(
                    f"Q-song-{entity}",
                    title,
                    artist,
                    entity,
                    album,
                    None,
                    now,
                    False,
                    release_date="1984",
                    performer_album_verified=True,
                ),
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=SameTitleWrongArtistProvider(),
        original_album_web=IndependentAlbumProvider(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "review_required"
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    assert candidates[0].artist == "Local Artist"
    assert candidates[0].title == "Shared Title"
    assert candidates[0].album == "Local Original Album"
    assert candidates[0].provider.startswith("Filename")


@pytest.mark.parametrize(
    ("filename", "provider_title", "provider_artist"),
    (
        ("Filename Artist - Shared Title.mp3", "Shared Title", "Different Artist"),
        (
            "The Charlie Daniels Band - In America.mp3",
            "In America",
            "Austin French",
        ),
        (
            "Jackson Browne - Somebody's Baby.mp3",
            "Somebody's Baby",
            "Pat Benatar",
        ),
        ("Peter Frampton - Shine On.mp3", "Shine On", "Jeff Carson"),
        ("Lucifer's Friend - Vision.mp3", "Vision", "Unrelated Artist"),
    ),
)
def test_deep_research_leaves_same_title_other_artist_unresolved_without_filename_support(
    tmp_path: Path,
    filename: str,
    provider_title: str,
    provider_artist: str,
) -> None:
    """Title and duration alone cannot turn a cross-artist search result into a proposal."""

    now = datetime(2026, 8, 25, tzinfo=UTC)
    path = tmp_path / filename
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now, duration=181.0)
    recording_id = "88888888-8888-4888-8888-888888888888"

    class WrongArtistProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    recording_id,
                    provider_title,
                    provider_artist,
                    181_000,
                    1.0,
                    now,
                    False,
                ),
            )

        def recording(self, requested_id: str, **_kwargs: object) -> MusicBrainzRecording:
            assert requested_id == recording_id
            return MusicBrainzRecording(
                requested_id,
                provider_title,
                provider_artist,
                181_000,
                (
                    MusicBrainzRelease(
                        "88888888-8888-4888-8888-111111111111",
                        f"{provider_artist} Album",
                        "1984",
                        "US",
                        "Official",
                        "88888888-8888-4888-8888-222222222222",
                        f"{provider_artist} Album",
                        "1984",
                        (),
                        "Album",
                    ),
                ),
                now,
                False,
            )

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=WrongArtistProvider(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "unresolved"
    assert outcome.candidate_count == 0
    with session_factory() as session:
        assert IdentificationReviewRepository(session).list_current_candidates(path, limit=10) == []


def test_deep_research_cancels_before_first_provider_request(tmp_path: Path) -> None:
    now = datetime(2026, 8, 7, tzinfo=UTC)
    path = tmp_path / "Artist - Song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now)
    provider = FakeDeepResearchProvider(now)

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=provider,
        now=lambda: now,
    ).identify(path, is_cancelled=lambda: True)

    assert outcome.disposition == "cancelled"
    assert provider.searches == []
    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None and inventory.identification_state == "blocked"


def test_deep_research_watchdog_fails_retryably_after_the_track_budget(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 7, tzinfo=UTC)
    path = tmp_path / "Ray Charles - Hit the Road Jack.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(session_factory, path, now=now)
    clock = [0.0]

    class SlowProvider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            clock[0] = 181.0
            return ()

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            raise AssertionError(recording_id)

    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=SlowProvider(),
        now=lambda: now,
        maximum_elapsed_seconds=180,
        monotonic_clock=lambda: clock[0],
    ).identify(path)

    assert outcome.disposition == "failed_retryable"
    assert "safety budget" in outcome.summary
    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
        run = session.scalar(select(IdentificationRunModel))
    assert inventory is not None and inventory.identification_state == "failed"
    assert run is not None and run.final_disposition == "failed_retryable"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Song (Radio Edit)", "Song"),
        ("Song [DJ Mix]", "Song"),
        ("Song (Acoustic)", "Song (Acoustic)"),
    ],
)
def test_variant_helpers_are_explicit_and_duration_scoring_is_bounded(
    title: str, expected: str
) -> None:
    assert _without_variant(title) == expected
    assert _split_artist_title("Artist — Song") == ("Artist", "Song")
    assert _variant_label(title) in {"radio edit", "dj mix", None}
    assert _duration_similarity(180.0, 180000) == 1.0
    assert _duration_similarity(180.0, 260000) == 0.0
    assert _duration_similarity(None, 180000) == 0.0


@pytest.mark.parametrize(
    "options",
    [
        {"minimum_candidate_score": -0.1},
        {"maximum_candidates": 0},
        {"maximum_candidates": 10, "maximum_search_results": 5},
        {"maximum_elapsed_seconds": 29},
        {"maximum_stall_seconds": 9},
        {"maximum_elapsed_seconds": 30, "maximum_stall_seconds": 31},
    ],
)
def test_deep_research_configuration_rejects_unsafe_bounds(
    tmp_path: Path, options: dict[str, object]
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with pytest.raises(ValueError, match="Deep Research"):
        DeepResearchService(
            session_factory=session_factory,
            musicbrainz=FakeDeepResearchProvider(datetime(2026, 8, 7, tzinfo=UTC)),
            now=lambda: datetime(2026, 8, 7, tzinfo=UTC),
            **options,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize("enabled", [False, True])
def test_deep_research_exact_edition_appears_in_why_and_preserves_album(tmp_path, enabled):
    from mutagen.id3 import ID3, TXXX

    from beatneat.providers.musicbrainz_tracklists import ReleaseTrack, ReleaseTracklist

    now = datetime(2026, 11, 23, tzinfo=UTC)
    path = tmp_path / "2 Live Crew - Me So horny.mp3"
    barcode = "012345678905"
    tags = ID3()
    tags.add(TXXX(encoding=3, desc="BARCODE", text=[barcode]))
    tags.save(path)
    snapshot = path.stat()
    original = path.read_bytes()
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=snapshot.st_size,
            modified_time_ns=snapshot.st_mtime_ns,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="synthetic-fingerprint",
            duration_seconds=239.2,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="test",
            scoring_policy_version="test",
            now=now,
        )
        work.store_provider_result(
            identification_run_id=run.id,
            provider_lookup_job_id=None,
            provider="acoustid",
            result_kind="fingerprint_match",
            external_id="synthetic",
            payload={"score": 0.98, "recording_ids": [_RECORDING_ID]},
            from_cache=False,
            retrieved_at=now,
        )
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="review_required",
            summary="Test fixture",
            now=now,
        )
        session.commit()

    class Gateway:
        def __init__(self):
            self.keys = []

        def exact_editions(self, kind, value, *, is_cancelled=None):
            self.keys.append((kind, value))
            return (
                ReleaseTracklist(
                    "00000000-1111-4111-8111-111111111111",
                    "Later Compilation",
                    "Sample Artist",
                    None,
                    None,
                    (ReleaseTrack(2, 3, "Example Song", "Sample Artist", 239.5, _RECORDING_ID),),
                ),
            )

    gateway = Gateway()
    outcome = DeepResearchService(
        session_factory=factory,
        musicbrainz=FakeDeepResearchProvider(now),
        now=lambda: now,
        exact_edition_gateway=gateway if enabled else None,
    ).identify(path)
    assert outcome.disposition == "review_required"
    with factory() as session:
        review = IdentificationReviewRepository(session)
        candidate = review.list_current_candidates(path, limit=1)[0]
        dossier = review.get_dossier(candidate.id)
        why = review.why_document(candidate.id)
    assert candidate.album == "As Nasty as They Wanna Be"
    assert candidate.provider_release_id == _RELEASE_ID
    assert dossier is not None and why is not None
    evidence = [item for item in dossier.evidence if item.kind == "exact_source_edition"]
    rows = [source for source in why.sources if source.id == "exact_source_edition"]
    assert path.read_bytes() == original
    if enabled:
        assert gateway.keys == [("barcode", barcode)]
        assert len(evidence) == len(rows) == 1
        assert barcode in rows[0].detail
        assert "Later Compilation, disc 2, track 3" in rows[0].detail
    else:
        assert not gateway.keys and not evidence and not rows


@pytest.mark.parametrize("state", ["disabled", "verified", "changed"])
def test_research_source_editions_use_local_toc_and_exact_discogs_link(tmp_path, state):
    from beatneat.audio.cd_edition_toc import disc_id
    from beatneat.audio.synthetic_media import write_flac
    from beatneat.providers.discogs_release import DiscogsReleaseFacts, DiscogsTrack
    from beatneat.providers.musicbrainz_tracklists import ReleaseTrack, ReleaseTracklist

    now = datetime(2026, 11, 23, tzinfo=UTC)
    directory = tmp_path / "Source Album"
    path = write_flac(
        directory / "Sample Quartet - Lantern Song.flac",
        seconds=30,
        sample_rate=44_100,
        channels=2,
        comments={"DISCOGS_RELEASE_ID": "https://www.discogs.com/release/12345-Sample-Quartet"},
    )
    write_flac(directory / "Snow.flac", seconds=4, sample_rate=44_100, channels=2)
    cue_text = (
        f'FILE "{path.name}" WAVE\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n'
        'FILE "Snow.flac" WAVE\nTRACK 02 AUDIO\nINDEX 01 00:00:00\n'
    )
    cue = directory / "Source Album.cue"
    cue.write_text(cue_text, encoding="utf-8")
    snapshot = path.stat()
    original = path.read_bytes()
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=snapshot.st_size,
            modified_time_ns=snapshot.st_mtime_ns,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="synthetic-fingerprint",
            duration_seconds=30,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="test",
            scoring_policy_version="test",
            now=now,
        )
        work.store_provider_result(
            identification_run_id=run.id,
            provider_lookup_job_id=None,
            provider="acoustid",
            result_kind="fingerprint_match",
            external_id="synthetic",
            payload={"score": 0.98, "recording_ids": [_RECORDING_ID]},
            from_cache=False,
            retrieved_at=now,
        )
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="review_required",
            summary="Test fixture",
            now=now,
        )
        session.commit()

    class RecordingGateway(FakeDeepResearchProvider):
        def search_recordings(self, **kwargs):
            (hit,) = super().search_recordings(**kwargs)
            return (
                replace(
                    hit, title="Lantern Song", artist_credit="Sample Quartet", duration_ms=30000
                ),
            )

        def recording(self, recording_id, **kwargs):
            recording = super().recording(recording_id, **kwargs)
            (release,) = recording.releases
            return replace(
                recording,
                title="Lantern Song",
                artist_credit="Sample Quartet",
                duration_ms=30000,
                releases=(
                    replace(release, title="First Record", release_group_title="First Record"),
                ),
            )

    calls = []

    class Editions:
        def exact_editions(self, kind, value, *, is_cancelled=None):
            calls.append((kind, value))
            if state == "changed":
                cue.write_text(cue_text + "\nREM Changed\n", encoding="utf-8")
            return (
                ReleaseTracklist(
                    "00000000-1111-4111-8111-111111111111",
                    "Bonus Edition",
                    "Sample Quartet",
                    None,
                    None,
                    (ReleaseTrack(1, 1, "Lantern Song", "Sample Quartet", 30, _RECORDING_ID),),
                ),
            )

    class Discogs:
        def release(self, release_id, *, require_source_edition_tracklist, is_cancelled=None):
            assert require_source_edition_tracklist
            calls.append(("discogs", release_id))
            return DiscogsReleaseFacts(
                release_id=12345,
                master_id=None,
                title="Other Edition",
                artists=("Sample Quartet",),
                year=2024,
                released=None,
                country=None,
                formats=(),
                labels=(),
                tracklist=(DiscogsTrack("A1", "Lantern Song", 30000),),
                image_url=None,
                thumbnail_url=None,
                retrieved_at=now,
                from_cache=False,
                source_edition_tracklist_verified=True,
            )

    outcome = DeepResearchService(
        session_factory=factory,
        musicbrainz=RecordingGateway(now),
        now=lambda: now,
        exact_edition_gateway=None if state == "disabled" else Editions(),
        discogs_release=Discogs(),
    ).identify(path)
    assert outcome.disposition == "review_required"
    with factory() as session:
        review = IdentificationReviewRepository(session)
        candidate = review.list_current_candidates(path, limit=1)[0]
        why = review.why_document(candidate.id)
    assert candidate.album == "First Record"
    assert candidate.provider_release_id == _RELEASE_ID
    assert why is not None and path.read_bytes() == original
    rows = {
        row.id: row.detail
        for row in why.sources
        if row.id in {"exact_source_edition", "discogs_source_edition"}
    }
    if state != "disabled":
        assert calls == [("disc_id", disc_id((0, 2250), 2550)), ("discogs", 12345)]
    else:
        assert not calls
    if state == "verified":
        assert "CUE sheet disc ID" in rows["exact_source_edition"]
        assert "Other Edition, track A1" in rows["discogs_source_edition"]
    else:
        assert not rows


@pytest.mark.parametrize("proposals_on", [False, True], ids=["off", "on"])
def test_matching_discogs_styles_become_genre_proposals_only_when_the_setting_is_on(
    tmp_path, proposals_on
):
    """0.8.58 (genre_discogs_style_proposals, owner 2026-11-26): off, research reads no styles
    and proposes no Discogs genre; on, the proven release's matching style joins the proposal's
    genres under its MusicBrainz name, with evidence that links the Discogs release."""

    from beatneat.application.discogs_style_genres import (
        DISCOGS_STYLE_GENRE,
        DiscogsStyleGenres,
    )
    from beatneat.audio.synthetic_media import write_flac
    from beatneat.config import UserSettings
    from beatneat.domain.genre_policy import GenrePolicy
    from beatneat.providers.discogs_release import DiscogsReleaseFacts, DiscogsTrack
    from beatneat.providers.musicbrainz_tracklists import ReleaseTrack, ReleaseTracklist

    now = datetime(2026, 11, 26, tzinfo=UTC)
    directory = tmp_path / "Source Album"
    path = write_flac(
        directory / "Sample Quartet - Lantern Song.flac",
        seconds=30,
        sample_rate=44_100,
        channels=2,
        comments={"DISCOGS_RELEASE_ID": "https://www.discogs.com/release/12345-Sample-Quartet"},
    )
    write_flac(directory / "Snow.flac", seconds=4, sample_rate=44_100, channels=2)
    (directory / "Source Album.cue").write_text(
        f'FILE "{path.name}" WAVE\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n'
        'FILE "Snow.flac" WAVE\nTRACK 02 AUDIO\nINDEX 01 00:00:00\n',
        encoding="utf-8",
    )
    snapshot = path.stat()
    original = path.read_bytes()
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=snapshot.st_size,
            modified_time_ns=snapshot.st_mtime_ns,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="synthetic-fingerprint",
            duration_seconds=30,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="test",
            scoring_policy_version="test",
            now=now,
        )
        work.store_provider_result(
            identification_run_id=run.id,
            provider_lookup_job_id=None,
            provider="acoustid",
            result_kind="fingerprint_match",
            external_id="synthetic",
            payload={"score": 0.98, "recording_ids": [_RECORDING_ID]},
            from_cache=False,
            retrieved_at=now,
        )
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="review_required",
            summary="Test fixture",
            now=now,
        )
        session.commit()

    class RecordingGateway(FakeDeepResearchProvider):
        def search_recordings(self, **kwargs):
            (hit,) = super().search_recordings(**kwargs)
            return (
                replace(
                    hit, title="Lantern Song", artist_credit="Sample Quartet", duration_ms=30000
                ),
            )

        def recording(self, recording_id, **kwargs):
            recording = super().recording(recording_id, **kwargs)
            (release,) = recording.releases
            return replace(
                recording,
                title="Lantern Song",
                artist_credit="Sample Quartet",
                duration_ms=30000,
                genres=("Pop",),
                releases=(
                    replace(release, title="First Record", release_group_title="First Record"),
                ),
            )

    class Editions:
        def exact_editions(self, kind, value, *, is_cancelled=None):
            return (
                ReleaseTracklist(
                    "00000000-1111-4111-8111-111111111111",
                    "Bonus Edition",
                    "Sample Quartet",
                    None,
                    None,
                    (ReleaseTrack(1, 1, "Lantern Song", "Sample Quartet", 30, _RECORDING_ID),),
                ),
            )

    calls = []

    def facts(*, styles):
        return DiscogsReleaseFacts(
            release_id=12345,
            master_id=None,
            title="Other Edition",
            artists=("Sample Quartet",),
            year=2024,
            released=None,
            country=None,
            formats=(),
            labels=(),
            tracklist=(DiscogsTrack("A1", "Lantern Song", 30000),),
            image_url=None,
            thumbnail_url=None,
            retrieved_at=now,
            from_cache=False,
            source_edition_tracklist_verified=True,
            styles=styles,
        )

    class Discogs:
        def release(self, release_id, *, require_source_edition_tracklist, is_cancelled=None):
            calls.append(("release", release_id))
            # The release cache serves no styles.
            return facts(styles=())

        def release_with_styles(self, release_id, *, is_cancelled=None):
            calls.append(("styles", release_id))
            return facts(styles=("Synth-pop", "Not A Real Genre Name"))

    discogs = Discogs()
    settings = UserSettings(genre_discogs_style_proposals=proposals_on)
    DeepResearchService(
        session_factory=factory,
        musicbrainz=RecordingGateway(now),
        now=lambda: now,
        exact_edition_gateway=Editions(),
        discogs_release=discogs,
        discogs_style_genres=(
            DiscogsStyleGenres(gateway=discogs, session_factory=factory, settings=settings)
            if settings.genre_discogs_style_proposals
            else None
        ),
    ).identify(path)
    from beatneat.db.models import CandidateEvidenceModel

    with factory() as session:
        review = IdentificationReviewRepository(session)
        candidate = review.list_current_candidates(path, limit=1)[0]
        why = review.why_document(candidate.id)
        style_evidence = session.scalars(
            select(CandidateEvidenceModel).where(
                CandidateEvidenceModel.candidate_id == candidate.id,
                CandidateEvidenceModel.kind == DISCOGS_STYLE_GENRE,
            )
        ).all()
    assert path.read_bytes() == original
    genres = GenrePolicy().parts(candidate.genre)
    if not proposals_on:
        assert calls == [("release", 12345)]
        assert "synth-pop" not in genres
        assert style_evidence == []
        return
    assert calls == [("release", 12345), ("styles", 12345)]
    # The proposal keeps its own genre and adds the style under its MusicBrainz name.
    assert genres == ("Pop", "synth-pop")
    (item,) = style_evidence
    assert item.supports and item.source_url == "https://www.discogs.com/release/12345"
    assert '"synth-pop"' in item.summary and "Data provided by Discogs" in item.summary
    assert "Synth-pop" not in item.summary  # the style's own label is not kept
    assert why is not None
    assert any(row.id == "discogs" for row in why.sources)
