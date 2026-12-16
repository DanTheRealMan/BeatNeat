"""v0.7.18 research quality: accents, copy markers, look-alike credits, release-credit aliases.

Each case reproduces a library track that Deep Research left without any candidate although
MusicBrainz held the song (reconstructed offline from saved provider evidence).
"""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application.deep_research_service import (
    DeepResearchService,
    _alias_credited_releases,
    _lead_credited_artist,
    _normalize,
    _primary_artist,
    research_cues,
)
from beatneat.application.proposal_quality import (
    assess_filename_proposal,
    explicit_filename_identity,
    filename_declares_variant,
    filename_stem_without_copy_marker,
)
from beatneat.application.release_policy import (
    fold_latin_diacritics,
    is_compilation_context,
    looks_like_compilation_title,
    original_album_rank_bonus,
    release_belongs_to_recording_artist,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.artist_credit import artist_credit_for_policy
from beatneat.providers.itunes import _looks_like_compilation_collection
from beatneat.providers.musicbrainz import (
    MusicBrainzArtistIdentity,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)

_NOW = datetime(2026, 9, 28, tzinfo=UTC)
_BLAND_ID = "66ebc271-6a26-4fe7-848b-f217da119d92"
_RECORDING_ID = "f9f1792e-df24-4789-a07b-274e6f06b610"
_BLAND = "Bobby \u201cBlue\u201d Bland"


def _release(
    release_id: str,
    title: str,
    date: str,
    *types: str,
    primary: str = "Album",
    credit: str | None = None,
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id, title, date, "US", "Official", "group-" + release_id, title, date, types,
        primary, credit,
    )  # fmt: skip


def _bland_recording(*, aliases: tuple[str, ...] = ()) -> MusicBrainzRecording:
    return MusicBrainzRecording(
        _RECORDING_ID,
        "Turn on Your Love Light",
        _BLAND,
        157600,
        (
            _release(
                "single",
                "Turn On Your Love Light / You\u2019re the One (That I Need)",
                "1961",
                primary="Single",
                credit="Bobby Bland",
            ),
            _release("album", "Here\u2019s the Man!!!", "1962", credit="Dynamic Bobby Bland"),
            _release("va", "Solid Gold Soul 1962", "1991", "Compilation", credit="Various Artists"),
        ),
        _NOW,
        False,
        artist_identities=(
            MusicBrainzArtistIdentity(_BLAND_ID, _BLAND, _BLAND, "Bland, Bobby", aliases),
        ),
    )


# ---- look-alike characters and accents ---------------------------------------------------------


def test_latin_accents_fold_for_comparison_but_other_marks_stay() -> None:
    assert fold_latin_diacritics("Janelle Mon\u00e1e") == "Janelle Monae"
    assert fold_latin_diacritics("Mo\u0308tley Cru\u0308e") == "Motley Crue"
    # Compatibility look-alikes fold to ASCII: U+2024 ONE DOT LEADER is a period.
    assert fold_latin_diacritics("Feat\u2024") == "Feat."
    # Japanese voiced kana keep their voicing mark (GA is not KA).
    assert fold_latin_diacritics("\u30ac") == "\u30ac"
    assert _normalize("Janelle Mon\u00e1e") == _normalize("Janelle Monae")


def test_accented_featured_credit_agrees_with_an_unaccented_filename(tmp_path: Path) -> None:
    """Janelle Monae - Dance or Die.mp3: the right recording was dropped as an artist conflict."""

    path = tmp_path / "Janelle Monae - Dance or Die.mp3"
    assessment = assess_filename_proposal(
        path, title="Dance or Die", artist="Janelle Mon\u00e1e feat. Saul Williams"
    )
    assert assessment.state == "agrees"
    # Normal ASCII behavior is unchanged: another artist still conflicts.
    assert (
        assess_filename_proposal(path, title="Dance or Die", artist="Saul Williams").state
        == "artist_conflict"
    )
    assert (
        assess_filename_proposal(path, title="Dance or Die", artist="Janelle Monae").state
        == "agrees"
    )


def test_typographic_nickname_quotes_agree_with_a_plain_filename(tmp_path: Path) -> None:
    for filename in (
        "Bobby 'Blue' Bland - Turn on Your Love Light.mp3",
        "Bobby Blue Bland - Turn on Your Love Light.mp3",
        'Bobby "Blue" Bland - Turn on Your Love Light.mp3',
    ):
        assert (
            assess_filename_proposal(
                tmp_path / filename, title="Turn On Your Love Light", artist=_BLAND
            ).state
            == "agrees"
        ), filename


@pytest.mark.parametrize(
    ("credit", "primary", "lead"),
    [
        # U+2024 ONE DOT LEADER after "Feat" is a featuring separator.
        ("Janelle Mon\u00e1e Feat\u2024 Saul Williams", "Janelle Mon\u00e1e", "Janelle Mon\u00e1e"),
        # U+2044 FRACTION SLASH and U+2215 DIVISION SLASH separate joint credits.
        (
            "Lynn White \u2044 J\u2024 Blackfoot",
            "Lynn White \u2044 J\u2024 Blackfoot",
            "Lynn White",
        ),
        ("Lynn White \u2215 J. Blackfoot", "Lynn White \u2215 J. Blackfoot", "Lynn White"),
        # ASCII credits keep their existing behavior.
        ("Santana feat. Rob Thomas", "Santana", "Santana"),
        ("Lynn White / J. Blackfoot", "Lynn White / J. Blackfoot", "Lynn White"),
        ("Bing Crosby & Grace Kelly", "Bing Crosby & Grace Kelly", "Bing Crosby"),
        (_BLAND, _BLAND, _BLAND),
    ],
)
def test_look_alike_credit_separators(credit: str, primary: str, lead: str) -> None:
    assert _primary_artist(credit) == primary
    assert _lead_credited_artist(_primary_artist(credit)) == lead


def test_look_alike_featuring_dot_follows_the_featured_artist_policy() -> None:
    credit = "Janelle Mon\u00e1e Feat\u2024 Saul Williams"
    assert artist_credit_for_policy(credit, "primary_only") == "Janelle Mon\u00e1e"
    assert (
        artist_credit_for_policy(credit, "include_featured", "feat.")
        == "Janelle Mon\u00e1e feat. Saul Williams"
    )


# ---- duplicate-copy filename markers ------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "identity"),
    [
        ("Janelle Monae - Dance or Die-Copy(1).mp3", ("Janelle Monae", "Dance or Die")),
        (
            "James Brown - Super Bad (parts 1&2)-Copy(1).mp3",
            ("James Brown", "Super Bad (parts 1&2)"),
        ),
        ("Artist - Title - Copy.mp3", ("Artist", "Title")),
        ("Artist - Title - Copy (2).mp3", ("Artist", "Title")),
        ("Artist - Title.mp3", ("Artist", "Title")),
        # A title that merely ends in the word is not a copy marker.
        ("The Buckinghams - Carbon Copy.mp3", ("The Buckinghams", "Carbon Copy")),
    ],
)
def test_duplicate_copy_markers_are_not_part_of_the_filename_title(
    filename: str, identity: tuple[str, str]
) -> None:
    assert explicit_filename_identity(Path(filename)) == identity


def test_copy_marker_keeps_a_declared_variant_and_an_unparsed_stem() -> None:
    assert filename_declares_variant(Path("Artist - Song (Radio Edit)-Copy(1).mp3"))
    assert filename_stem_without_copy_marker(Path("01 - Monster-Copy(1).mp3")) == "01 - Monster"
    # A stem that is nothing but the marker is kept rather than emptied.
    assert filename_stem_without_copy_marker(Path("-Copy(1).mp3")) == "-Copy(1)"


def test_copy_of_a_featured_track_searches_the_title_and_its_agreeing_tags(tmp_path: Path) -> None:
    """Dance or Die-Copy(1): only "Dance or Die-Copy(1)" was searched and nothing was found."""

    inventory = SimpleNamespace(
        path=tmp_path / "Janelle Monae - Dance or Die-Copy(1).mp3",
        title="Dance Or Die",
        artist="Janelle Mon\u00e1e Feat\u2024 Saul Williams",
    )
    cues = research_cues(inventory)  # type: ignore[arg-type]
    assert (cues[0].title, cues[0].artist, cues[0].source) == (
        "Dance or Die",
        "Janelle Monae",
        "filename",
    )
    assert all("Copy" not in cue.title for cue in cues)
    # Before 0.7.18 the accent made the tags "disagree" with the filename and they were dropped.
    sources = {cue.source: cue for cue in cues}
    assert sources["current tags"].artist == "Janelle Mon\u00e1e Feat\u2024 Saul Williams"
    # The tag credit's primary artist is the filename's artist once accents fold, so no
    # duplicate search is spent on it.
    assert "current tags primary artist" not in sources


def test_a_copy_without_an_explicit_artist_searches_the_plain_title(tmp_path: Path) -> None:
    inventory = SimpleNamespace(
        path=tmp_path / "01 - Monster-Copy(1).mp3", title=None, artist="The Automatic"
    )
    cues = research_cues(inventory)  # type: ignore[arg-type]
    assert cues[0].title == "Monster"


# ---- "Years of" album titles ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "collection"),
    [
        ("Years of Tears", False),
        ("Years Of Tears", False),
        ("Years of Refusal", False),
        ("The Best Years of Our Lives", False),
        ("100 Years of Bill Haley", True),
        ("Fifty Years of Soul", True),
        ("Twenty\u2010Five Years of Hits", True),
        ("The Golden Years of Dutch Pop Music", True),
    ],
)
def test_only_a_counted_years_of_title_is_a_collection(title: str, collection: bool) -> None:
    assert looks_like_compilation_title(title) is collection
    assert _looks_like_compilation_collection(title) is collection


def test_years_of_tears_is_the_artists_own_studio_album() -> None:
    """There's a Stranger in My House: the 1993 studio album was rejected by its title alone."""

    release = _release("years", "Years of Tears", "1993", credit=_BLAND)
    assert not is_compilation_context(release, recording_artist=_BLAND)
    assert original_album_rank_bonus(release, recording_artist=_BLAND) == 0.14


# ---- release credits under another name of the same artist --------------------------------------


def test_release_credits_resolve_through_the_artists_provider_names() -> None:
    """Turn On Your Love Light: single "Bobby Bland", album "Dynamic Bobby Bland" (1961/1962)."""

    recording = _bland_recording()
    single, album, compilation = recording.releases
    assert not release_belongs_to_recording_artist(single, _BLAND)
    assert original_album_rank_bonus(album, recording_artist=_BLAND) == 0.0

    resolved = _alias_credited_releases(
        recording, ("Bobby Bland", "Dynamic Bobby Bland", "Various Artists", "")
    )

    resolved_single, resolved_album, resolved_compilation = resolved.releases
    assert resolved_single.artist_credit == _BLAND
    assert resolved_album.artist_credit == _BLAND
    assert original_album_rank_bonus(resolved_album, recording_artist=_BLAND) == 0.14
    # A Various Artists compilation is never the act's own release.
    assert resolved_compilation == compilation
    assert recording.releases[1].artist_credit == "Dynamic Bobby Bland"


def test_release_credit_resolution_needs_a_known_name_of_one_artist() -> None:
    recording = _bland_recording()
    # Without a provider-backed alias the credit stays another act's, and nothing is copied.
    assert _alias_credited_releases(recording, ("Bobby Blandx", "B. B. King")) is recording
    assert _alias_credited_releases(recording, ()) is recording
    duet = MusicBrainzRecording(
        "duet",
        "May the Best Man Win",
        "Lynn White / J. Blackfoot",
        238000,
        (_release("solo", "The New Me", "1988", credit="Lynn White"),),
        _NOW,
        False,
        artist_identities=(
            MusicBrainzArtistIdentity("lynn", "Lynn White"),
            MusicBrainzArtistIdentity("blackfoot", "J. Blackfoot"),
        ),
    )
    assert _alias_credited_releases(duet, ("Lynn White",)) is duet


def test_deep_research_proposes_the_album_credited_under_an_artist_alias(tmp_path: Path) -> None:
    """End to end with fakes: the alias comes from the stored search hit's provider identity.

    MusicBrainz recording lookups carry no aliases; search hits do, and every stored hit feeds
    the provider alias graph that the dossier's release credits are resolved against.
    """

    path = tmp_path / "09 Bobby 'Blue' Bland - Turn on Your Love Light.mp3"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Turn On Your Love Light",
            artist=_BLAND,
            album="Best Of The Blues",
            album_artist="Various Artists",
            track_number=9,
            track_total=10,
            disc_number=None,
            disc_total=None,
            year=1990,
            date="1990",
            genre=None,
            artwork_count=1,
            duration_seconds=156.0,
            bitrate=192000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=156.0,
            generated_at=_NOW,
        )
        session.commit()

    hit_identity = MusicBrainzArtistIdentity(
        _BLAND_ID, _BLAND, _BLAND, "Bland, Bobby", ("Bobby Bland", "Dynamic Bobby Bland")
    )

    class Provider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            return (
                MusicBrainzSearchHit(
                    _RECORDING_ID,
                    "Turn on Your Love Light",
                    _BLAND,
                    157600,
                    1.0,
                    _NOW,
                    False,
                    artist_identities=(hit_identity,),
                ),
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            assert recording_id == _RECORDING_ID
            return _bland_recording()

    outcome = DeepResearchService(
        session_factory=factory, musicbrainz=Provider(), now=lambda: _NOW
    ).identify(path)

    assert outcome.candidate_count >= 1
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=5)
    assert candidates[0].album == "Here\u2019s the Man!!!"
    assert candidates[0].original_release_date == "1962"
    # The stored dossier keeps MusicBrainz's own release credits as evidence.
    with factory() as session:
        stored = IdentificationWorkRepository(session).provider_artist_aliases(
            provider="musicbrainz", provider_artist_ids=(_BLAND_ID,)
        )
    assert "Dynamic Bobby Bland" in stored
