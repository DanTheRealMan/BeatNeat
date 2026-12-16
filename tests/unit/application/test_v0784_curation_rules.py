"""0.7.84: rules (p)-(z), each the default of a setting.

A re-review of held rows raised eleven rule questions; each answer is the default of an
``album_choice_*`` setting and the alternative is its other choice
(docs/album-choice-rules.md, "Every rule and its setting"). The
fixtures are synthetic MusicBrainz data shaped like the held rows: The Lion King "The Morning
Report" (#153), Deftones "The Boy's Republic" (#125), Ice-T "Colors" (#796), Bobby Helms "Jingle
Bell Rock" (#773), Corey Taylor "Bother" and Van Morrison "Baby Please Don't Go" (#104, #306),
George Michael & Elton John (#96), Marvin Gaye "I Heard It Through the Grapevine" (#340), the
Four Seasons' 1988 remix (#144), The Electric Horseman (#132) and Matt Monro's EP (#60). Ruling (t)
is ``credit_model_classical_artist`` (test_v0779_research_evidence.py). No provider is contacted.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.temporary_inventory import temporary_inventory

from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    TrackCue,
    _collection_new_recording_candidates,
    _duet_second_artist_release_ids,
    _hits_collection_debut_candidates,
    _is_remix_recording,
    _shorter_take_catalog_albums,
    _SingerBands,
    _single_soundtrack_order,
    _song_released_no_later,
    _soundtrack_album_artist,
    _tracklist_repackages_earlier,
    _with_band_credit,
    _with_band_releases,
    _with_edition_only_release,
    curation_rules_0790_may_change,
    curation_rules_0791_may_change,
    curation_rules_may_change,
    deep_research_scoring_policy_version,
    identification_fixes_may_change,
    settled_deep_research_resolver_versions,
)
from beatneat.application.provider_runtime import album_choice_policy
from beatneat.application.release_policy import (
    ALBUM_CHOICE_RESEARCH_FIELDS,
    BAND_RELEASE_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    COLLECTION_NEW_RECORDING_MARKER,
    COLLECTION_REMIX_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    DUET_PARTNER_ALBUM_MARKER,
    DUET_SECOND_ARTIST_ALBUM_MARKER,
    DUET_SECOND_ARTIST_REVIEW_MARKER,
    EARLIER_COMPILATION_DEBUT_MARKER,
    EDITION_ONLY_RELEASE_MARKER,
    EXACT_CATALOG_TRACK_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
    HITS_COLLECTION_MARKER,
    IDENTIFICATION_ALBUM_CHOICE_POLICY,
    LATE_EDITION_CATALOG_PROOF_MARKER,
    LATER_REMAKE_MARKER,
    LONGER_TAKE_MARKER,
    ORIGINAL_SINGLE_MARKER,
    OTHER_VERSION_MARKER,
    SAME_DAY_SINGLE_FIRST_MARKER,
    SAME_DAY_SOUNDTRACK_FIRST_MARKER,
    SINGLE_KEPT_OVER_LATER_ALBUM_MARKER,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER,
    SOUNDTRACK_DEBUT_MARKER,
    SPLIT_SOUNDTRACK_MARKER,
    VA_ORIGINAL_MARKER,
    VARIOUS_ARTISTS,
    AlbumChoicePolicy,
    is_chronologically_plausible_original_album,
)
from beatneat.config import UserSettings
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal, CandidateRecord
from beatneat.providers.musicbrainz import (
    MusicBrainzArtistIdentity,
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)
from beatneat.providers.musicbrainz_bands import (
    ArtistBands,
    BandMembership,
    parse_band_memberships,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 10, 25, tzinfo=UTC)
_counter = [0]

# ---- fixtures ------------------------------------------------------------------------------------


def _release(
    title: str,
    date: str | None,
    *secondary: str,
    primary: str = "Album",
    credit: str,
    group: str | None = None,
    group_date: str | None = None,
    group_title: str | None = None,
    names: tuple[str, ...] | None = None,
    status: str = "Official",
) -> MusicBrainzRelease:
    _counter[0] += 1
    return MusicBrainzRelease(
        f"00000000-0000-4000-8784-{_counter[0]:012d}",
        title,
        date,
        "US",
        status,
        group or f"group-{title}",
        group_title or title,
        group_date or date,
        secondary,
        primary,
        credit,
        artist_credit_names=names,
    )


def _recording(
    number: int,
    title: str,
    artist: str,
    *releases: MusicBrainzRelease,
    names: tuple[str, ...] | None = None,
    duration_ms: int = 240_000,
    disambiguation: str | None = None,
) -> MusicBrainzRecording:
    return MusicBrainzRecording(
        f"11111111-0000-4000-8784-{number:012d}",
        title,
        artist,
        duration_ms,
        releases,
        _NOW,
        False,
        artist_identities=tuple(
            MusicBrainzArtistIdentity(f"22222222-0000-4000-8{index:03d}-{number:012d}", n, n, n)
            for index, n in enumerate(names or (artist,))
        ),
        disambiguation=disambiguation,
    )


class _Catalog:
    """MusicBrainz stand-in: search returns every recording; editions by release group."""

    def __init__(
        self,
        *recordings: MusicBrainzRecording,
        editions: dict[str, tuple[MusicBrainzEdition, ...]] | None = None,
    ) -> None:
        self.recordings = {item.recording_id: item for item in recordings}
        self.editions = editions or {}

    def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
        return tuple(
            MusicBrainzSearchHit(
                item.recording_id,
                item.title,
                item.artist_credit,
                item.duration_ms,
                1.0,
                _NOW,
                False,
                artist_identities=item.artist_identities,
                original_album_hint=True,
            )
            for item in self.recordings.values()
        )

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        return self.recordings[recording_id]

    def release_group_editions(self, group: str, **_kwargs: object) -> tuple[Any, ...]:
        return self.editions.get(group, ())

    def artist_singles(self, *_args: object, **_kwargs: object) -> tuple[Any, ...]:
        return ()


class _NoCatalogs:
    def search_original_albums(self, **_kwargs: object) -> tuple[Any, ...]:
        return ()


class _Bands:
    """The band-membership gateway: the bands of every artist ID asked, and the IDs asked."""

    def __init__(self, *bands: str) -> None:
        self.names = bands
        self.asked: list[str] = []

    def bands(self, artist_id: str, **_kwargs: object) -> ArtistBands:
        self.asked.append(artist_id)
        return ArtistBands(
            artist_id,
            tuple(
                BandMembership(f"33333333-0000-4000-8784-{index:012d}", name)
                for index, name in enumerate(self.names)
            ),
            _NOW,
            True,
        )


def _research(
    catalog: _Catalog,
    *,
    title: str,
    artist: str,
    album: str,
    album_artist: str | None = "Various Artists",
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    bands: _Bands | None = None,
) -> list[CandidateRecord]:
    """Research one synthetic file; its proposals in research rank order."""

    with temporary_inventory() as (folder, factory):
        path = folder / f"{artist} - {title}.mp3"
        with factory() as session:
            repository = InventoryRepository(session)
            record = repository.upsert_discovered_file(
                path=path, size_bytes=4096, modified_time_ns=1, status="ok"
            )
            repository.mark_inspected(
                path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
                album_artist=album_artist, track_number=1, track_total=12, disc_number=None,
                disc_total=None, year=None, date=None, genre=None, artwork_count=1,
                duration_seconds=240.0, bitrate=192000, sample_rate=44100, channels=2,
            )  # fmt: skip
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="fingerprint",
                duration_seconds=240.0,
                generated_at=_NOW,
            )
            session.commit()
        DeepResearchService(
            session_factory=factory,
            musicbrainz=catalog,
            original_album_web=_NoCatalogs(),  # type: ignore[arg-type]
            now=lambda: _NOW,
            album_choice_policy=policy,
            musicbrainz_bands=bands,  # type: ignore[arg-type]
        ).identify(path)
        with factory() as session:
            candidates = IdentificationReviewRepository(session).list_current_candidates(
                path, limit=10
            )
        return sorted(candidates, key=lambda item: item.rank or 99)


def _proposal(
    album: str,
    date: str,
    summary: str = "Deep Research used tags. Human review remains required.",
    *,
    title: str = "The Morning Report",
    artist: str = "James Earl Jones",
    group: str = "group-lion-king",
    recording: str = "recording-1",
    release_id: str = "release-1",
) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=recording,
        provider_release_id=release_id,
        title=title,
        artist=artist,
        album=album,
        release_group_id=group,
        release_date=date,
        original_release_date=date,
        edition="US · Official",
        source_url=None,
        confidence_score=0.9,
        rank=1,
        query_summary=summary,
        retrieved_at=_NOW,
        recording_confidence_score=0.9,
        release_confidence_score=0.45,
    )


def _marked(*markers: str) -> str:
    return (
        "Deep Research used tags"
        + "".join(f"; {m}" for m in markers)
        + (". Human review remains required.")
    )


_RULINGS: dict[str, tuple[str, tuple[str, ...]]] = {
    # setting: (default, alternatives)
    "album_choice_edition_only_release": ("edition", ("review",)),
    "album_choice_same_day_single_soundtrack": ("artist_single", ("soundtrack", "review")),
    "album_choice_single_much_later_album": ("keep_single", ("later_album",)),
    "album_choice_band_credit": ("band", ("singer_name", "off")),
    "album_choice_duet_without_primary_album": (
        "second_artist_album",
        ("duet_single", "review"),
    ),
    "album_choice_longer_take": ("own_first_release", ("song_album",)),
    "album_choice_collection_remix": ("collection", ("original_album",)),
    "album_choice_promo_release": ("commercial_only", ("any_official",)),
    "album_choice_split_soundtrack": ("singer_and_composer", ("various_artists",)),
    "album_choice_repackage_release": ("compilation", ("album",)),
}

# ---- the settings, the stamp and resolver 33 -----------------------------------------------------


def test_the_defaults_are_the_rulings_and_keep_the_stamp() -> None:
    settings = UserSettings()
    for field, (default, _alternatives) in _RULINGS.items():
        assert getattr(settings, field) == default, field
    assert album_choice_policy(settings) == DEFAULT_ALBUM_CHOICE_POLICY
    assert DEFAULT_ALBUM_CHOICE_POLICY.research_stamp() == ""
    assert deep_research_scoring_policy_version(
        "earliest_album", "primary_only", "feat.", album_choice_policy(settings)
    ) == ("deep-v12-earliest_album-primary_only-feat")
    # Identification keeps the album-choice rules before ruling r.
    assert IDENTIFICATION_ALBUM_CHOICE_POLICY.single_much_later_album == "later_album"


@pytest.mark.parametrize(
    ("field", "value"),
    [(field, value) for field, (_d, values) in _RULINGS.items() for value in values],
)
def test_every_alternative_reaches_research_and_changes_the_stamp(field: str, value: str) -> None:
    policy = album_choice_policy(UserSettings(**{field: value}))  # type: ignore[arg-type]
    attribute = field.removeprefix("album_choice_")
    assert getattr(policy, attribute) == value
    assert attribute in ALBUM_CHOICE_RESEARCH_FIELDS
    assert policy.research_stamp().startswith("ac")


def test_resolver_33_is_the_newest_and_chains_to_32() -> None:
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    plain = SimpleNamespace(
        provider="musicbrainz-deep-research",
        album="Album",
        title="Song",
        artist="Act",
        rank=1,
        release_group_id="g",
        query_summary="Deep Research used tags, canonical primary album release context.",
    )
    versions = settled_deep_research_resolver_versions(240.0, 239.2, [plain])
    assert versions[:10] == (
        "42-identification-fixes",
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
        "39-owner-rulings-0795",
        "38-owner-rulings-0794",
        "37-owner-rulings-0792",
        "36-owner-rulings-1031",
        "35-owner-rulings-1030",
        "34-counted-duration",
        "33-owner-rulings",
    )


def _saved(summary: str, **changes: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": "Album",
        "title": "Song",
        "artist": "Act",
        "rank": 1,
        "release_group_id": "group",
        "album_artist": None,
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(
    ("run", "record", "changes"),
    [
        # Ruling p: a bonus-track lead and nothing else of the song.
        ([_saved(_marked(BONUS_EDITION_TRACK_MARKER))], None, True),
        (
            [
                _saved(_marked(BONUS_EDITION_TRACK_MARKER)),
                _saved("x", album="Other", release_group_id="other", rank=2),
            ],
            None,
            False,
        ),
        # Ruling q, r: any proposal of the run.
        (
            [_saved("x"), _saved(_marked(SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER), rank=2)],
            None,
            True,
        ),
        ([_saved(_marked(SINGLE_MUCH_LATER_ALBUM_MARKER))], None, True),
        # Rulings x, z: a Discogs proof.
        ([_saved("x", provider="discogs-release-proof")], None, True),
        # Ruling v: an edit's era unproven (a longer take may be the file).
        ([_saved(_marked("edit not released in the album's era v1"))], None, True),
        # Rulings s, w: the act's hits-collection debut; ruling z: the act's later EP.
        ([_saved(_marked("brand-new song first released on the act's own hits collection v1"))],
         None, True),
        ([_saved(_marked("the act's later EP counts as the single's album v1"))], None, True),
        # Ruling y: a soundtrack credited to several names.
        ([_saved(f"x, credited to several names (A & B); {VA_ORIGINAL_MARKER}.")], None, True),
        ([_saved(_marked(VA_ORIGINAL_MARKER))], None, False),
        # Ruling u: a duet credit without an album artist of its own.
        ([_saved("x", artist="A & B")], None, True),
        ([_saved("x", artist="A & B", album_artist="B")], None, False),
        # Nothing the rulings change; another provider.
        ([_saved("x")], None, False),
        ([_saved(_marked(BONUS_EDITION_TRACK_MARKER), provider="acoustid+musicbrainz")],
         None, False),
        # A run without proposals: only a soundtrack or Various Artists file.
        ([], SimpleNamespace(album="The Big Chill (Original Motion Picture Soundtrack)"), True),
        ([], SimpleNamespace(album="Album", album_artist="Various Artists"), True),
        ([], SimpleNamespace(album="Album", album_artist="Act"), False),
        ([], None, False),
    ],
)  # fmt: skip
def test_resolver_33_repeats_only_runs_the_rulings_can_change(
    run: list[Any], record: Any, changes: bool
) -> None:
    assert curation_rules_may_change(run, record) is changes
    versions = settled_deep_research_resolver_versions(240.0, 239.2, run, record)
    if identification_fixes_may_change(run, record):
        # 0.8.x (part F): a lead held for its length is researched again (the fingerprint
        # edit rule may accept it).
        assert versions == ("42-identification-fixes",)
    elif curation_rules_0791_may_change(run, record):
        # 0.7.91: resolver 36's rulings change it too (a hits-collection debut, ruling az).
        assert versions == (
            "42-identification-fixes",
            "41-recording-signals-0797",
            "40-owner-rulings-0796",
            "39-owner-rulings-0795",
            "38-owner-rulings-0794",
            "37-owner-rulings-0792",
            "36-owner-rulings-1031",
        )
    elif curation_rules_0790_may_change(run, record):
        # 0.7.90: resolver 35's rulings change it too (an unordered single and soundtrack).
        assert versions == (
            "42-identification-fixes",
            "41-recording-signals-0797",
            "40-owner-rulings-0796",
            "39-owner-rulings-0795",
            "38-owner-rulings-0794",
            "37-owner-rulings-0792",
            "36-owner-rulings-1031",
            "35-owner-rulings-1030",
        )
    elif changes:
        assert versions == (
            "42-identification-fixes",
            "41-recording-signals-0797",
            "40-owner-rulings-0796",
            "39-owner-rulings-0795",
            "38-owner-rulings-0794",
            "37-owner-rulings-0792",
            "36-owner-rulings-1031",
            "35-owner-rulings-1030",
            "34-counted-duration",
            "33-owner-rulings",
        )
    else:
        assert versions[:11] == (
            "42-identification-fixes",
            "41-recording-signals-0797",
            "40-owner-rulings-0796",
            "39-owner-rulings-0795",
            "38-owner-rulings-0794",
            "37-owner-rulings-0792",
            "36-owner-rulings-1031",
            "35-owner-rulings-1030",
            "34-counted-duration",
            "33-owner-rulings",
            "32-discogs-credit-proof",
        )


# ---- ruling p: a song only on an edition or the act's collection ---------------------------------


def _lion_king_releases() -> tuple[tuple[str, str, str, MusicBrainzRelease], ...]:
    special_au = _release(
        "The Lion King: Special Edition Soundtrack", "2003", "Soundtrack",
        credit="Elton John, Tim Rice & Hans Zimmer", group="group-lion-king",
        group_date="1994-05-31", group_title="The Lion King",
    )  # fmt: skip
    special_us = _release(
        "The Lion King (Special Edition Soundtrack)", "2003-09-30", "Soundtrack",
        credit="Elton John, Tim Rice, Hans Zimmer", group="group-lion-king",
        group_date="1994-05-31", group_title="The Lion King",
    )  # fmt: skip
    legacy = _release(
        "The Lion King: The Legacy Collection", "2014-06-24", "Soundtrack",
        credit="Elton John, Tim Rice, Hans Zimmer", group="group-lion-king",
        group_date="1994-05-31", group_title="The Lion King",
    )  # fmt: skip
    return (
        ("recording-2", "The Morning Report", "James Earl Jones", special_au),
        ("recording-2", "The Morning Report", "James Earl Jones", special_us),
        ("recording-1", "The Morning Report", "James Earl Jones", legacy),
    )


def _lacks_song(group: str, year: int, title: str) -> bool:
    """The original-era tracklist of the Lion King soundtrack (1994) lacks the song."""

    return (group, year, title) == ("group-lion-king", 1994, "The Morning Report")


def test_ruling_p_a_song_first_on_a_special_edition_takes_that_edition_and_its_date() -> None:
    """#153: the leading soundtrack proposal is dated by the 1994 group; the song was first
    released on the 2003 Special Edition (its full date before the Australian year alone)."""

    leading = _proposal(
        "The Lion King: Original Motion Picture Soundtrack",
        "1994-05-31",
        _marked(VA_ORIGINAL_MARKER, BONUS_EDITION_TRACK_MARKER),
    )

    (taken,) = _with_edition_only_release(
        (leading,), _lion_king_releases(), AlbumChoicePolicy(), _lacks_song
    )

    assert (taken.album, taken.original_release_date, taken.release_date) == (
        "The Lion King (Special Edition Soundtrack)",
        "2003-09-30",
        "2003-09-30",
    )
    assert taken.provider_recording_id == "recording-2"
    assert EDITION_ONLY_RELEASE_MARKER in taken.query_summary
    assert BONUS_EDITION_TRACK_MARKER not in taken.query_summary
    assert VA_ORIGINAL_MARKER in taken.query_summary  # still a soundtrack original, for Review


def test_ruling_p_a_later_edition_needs_the_original_tracklist_without_the_song() -> None:
    """Poe "Angry Johnny": MusicBrainz's first-year editions of "Hello" (1995) miss the song, but
    without the album's original tracklist known to lack it the 1996 edition is not taken."""

    leading = _proposal("The Lion King", "1994-05-31", _marked(BONUS_EDITION_TRACK_MARKER))

    def listed(*_args: object) -> bool:
        return False

    for lacks in (None, listed):
        assert _with_edition_only_release(
            (leading,), _lion_king_releases(), AlbumChoicePolicy(), lacks
        ) == (leading,)


def test_ruling_p_a_first_year_bonus_edition_keeps_the_albums_title_and_year() -> None:
    """#125: The Boy's Republic is a bonus track of some 2000 White Pony editions."""

    edition = _release(
        "White Pony", "2000-06-20", credit="Deftones", group="group-white-pony",
        group_date="2000-06-20",
    )  # fmt: skip
    leading = _proposal(
        "White Pony",
        "2000",
        _marked(BONUS_EDITION_TRACK_MARKER),
        title="The Boy's Republic",
        artist="Deftones",
        group="group-white-pony",
    )

    (taken,) = _with_edition_only_release(
        (leading,),
        (("recording-1", "The Boy's Republic", "Deftones", edition),),
        AlbumChoicePolicy(),
    )

    assert (taken.album, taken.original_release_date) == ("White Pony", "2000")
    assert EDITION_ONLY_RELEASE_MARKER in taken.query_summary
    assert BONUS_EDITION_TRACK_MARKER not in taken.query_summary


@pytest.mark.parametrize(
    "policy",
    [
        AlbumChoicePolicy(edition_only_release="review"),
        # Ruling a's review choice keeps every bonus album held.
        AlbumChoicePolicy(bonus_track_album="review"),
    ],
)
def test_ruling_p_under_review_the_bonus_album_stays_held(policy: AlbumChoicePolicy) -> None:
    leading = _proposal("The Lion King", "1994-05-31", _marked(BONUS_EDITION_TRACK_MARKER))

    assert _with_edition_only_release((leading,), _lion_king_releases(), policy) == (leading,)


def test_ruling_p_another_release_of_the_song_is_no_only_release() -> None:
    leading = _proposal("The Lion King", "1994-05-31", _marked(BONUS_EDITION_TRACK_MARKER))
    single = replace(
        _proposal("The Morning Report", "2003-08-01", group="group-single", release_id="single"),
        rank=2,
    )

    assert _with_edition_only_release(
        (leading, single), _lion_king_releases(), AlbumChoicePolicy()
    ) == (leading, single)


@pytest.mark.parametrize(
    "marker",
    [
        # A held-row replay: a remaster MusicBrainz links only to a deluxe edition
        # (The Who "Let's See Action", Tina Turner "We Don't Need Another Hero") carries one of
        # these, and is no bonus track of the deluxe edition.
        FINGERPRINT_DISAGREES_MARKER,
        LATER_REMAKE_MARKER,
        HITS_COLLECTION_MARKER,
        EARLIER_COMPILATION_DEBUT_MARKER,
        SOUNDTRACK_DEBUT_MARKER,
        SINGLE_MUCH_LATER_ALBUM_MARKER,
        # A catalog places the song on the album's original tracklist (Rozalla "Everybody's
        # Free"): MusicBrainz's editions only miss it.
        LATE_EDITION_CATALOG_PROOF_MARKER,
        EXACT_CATALOG_TRACK_MARKER,
        # The duet partner's album is not the act's (Baby Bash "Baby I'm Back" on Akon's Trouble).
        DUET_PARTNER_ALBUM_MARKER,
        OTHER_VERSION_MARKER,
    ],
)
def test_ruling_p_evidence_of_another_release_keeps_the_bonus_album(marker: str) -> None:
    leading = _proposal("The Lion King", "1994-05-31", _marked(BONUS_EDITION_TRACK_MARKER, marker))

    assert _with_edition_only_release(
        (leading,), _lion_king_releases(), AlbumChoicePolicy(), _lacks_song
    ) == (leading,)


def test_ruling_p_an_earlier_release_of_the_song_in_another_group_keeps_the_bonus_album() -> None:
    """A release of the song by the act in another group no later than the edition (as Sheena
    Easton's "For Your Eyes Only" soundtrack came before her album's edition) means the edition is
    not the song's only release."""

    elsewhere = _release(
        "Disney's Greatest", "2003", "Compilation", credit="Various Artists",
        group="group-other",
    )  # fmt: skip
    leading = _proposal("The Lion King", "1994-05-31", _marked(BONUS_EDITION_TRACK_MARKER))
    earlier = (
        *_lion_king_releases(),
        ("recording-9", "The Morning Report", "James Earl Jones", elsewhere),
    )

    # The same year counts as no later when either date is only a year.
    assert _with_edition_only_release((leading,), earlier, AlbumChoicePolicy(), _lacks_song) == (
        leading,
    )
    # A later release elsewhere (a 2014 collection) does not refute the edition.
    later = (
        *_lion_king_releases(),
        ("recording-9", "The Morning Report", "James Earl Jones", replace(
            elsewhere, date="2014-06-24",
        )),
    )  # fmt: skip
    (taken,) = _with_edition_only_release((leading,), later, AlbumChoicePolicy(), _lacks_song)
    assert EDITION_ONLY_RELEASE_MARKER in taken.query_summary


def test_ruling_p_an_edition_proposal_later_evidence_refutes_is_dropped() -> None:
    """A late-edition proposal (or an earlier pass's) that research then finds is a collection of
    earlier recordings (New Order "Confusion" on the 2023 "Low-Life" box) is dropped."""

    refuted = _proposal(
        "Low-Life", "2023", _marked(EDITION_ONLY_RELEASE_MARKER, HITS_COLLECTION_MARKER),
        title="Confusion", artist="New Order", group="group-low-life",
    )  # fmt: skip
    clean = replace(
        _proposal(
            "Low-Life", "2023", _marked(EDITION_ONLY_RELEASE_MARKER),
            title="Confusion", artist="New Order", group="group-low-life",
        ),
        rank=2,
    )  # fmt: skip

    assert _with_edition_only_release((refuted,), (), AlbumChoicePolicy()) == ()
    (kept,) = _with_edition_only_release((refuted, clean), (), AlbumChoicePolicy())
    assert kept == replace(clean, rank=1)
    # Under the review choice nothing is touched.
    assert _with_edition_only_release(
        (refuted,), (), AlbumChoicePolicy(edition_only_release="review")
    ) == (refuted,)


def test_ruling_p_the_late_edition_pass_runs_only_when_nothing_else_is_proposed() -> None:
    """The late-edition proposal is a last resort: it never displaces the act's collection or a
    compilation the first pass proposes (The Who "Let's See Action": "The Who Hits 50!", not the
    2023 "Who's Next | Life House")."""

    other = _proposal("The Who Hits 50!", "2014-10-27", title="Let's See Action", artist="The Who")
    edition = _proposal(
        "Who's Next | Life House", "2023-09-15", _marked(EDITION_ONLY_RELEASE_MARKER),
        title="Let's See Action", artist="The Who",
    )  # fmt: skip
    results: dict[bool, tuple[CandidateProposal, ...]] = {False: (other,), True: (edition,)}
    calls: list[bool] = []
    seen_edition = [True]

    def ranked_pass(*_args: object, late_editions: bool = False, **options: Any) -> Any:
        calls.append(late_editions)
        if seen_edition[0] and options.get("late_edition_seen") is not None:
            options["late_edition_seen"].append(True)
        return results[late_editions]

    service = DeepResearchService.__new__(DeepResearchService)
    service._ranked_proposals_pass = ranked_pass  # type: ignore[method-assign]
    inventory: Any = SimpleNamespace()

    assert service._ranked_proposals(inventory, [], (), fingerprint_leads=frozenset()) == (other,)
    assert calls == [False]
    results[False] = ()
    calls.clear()
    assert service._ranked_proposals(inventory, [], ()) == (edition,)
    assert calls == [False, True]
    # Without a late edition in the first pass there is no second.
    seen_edition[0] = False
    calls.clear()
    assert service._ranked_proposals(inventory, [], ()) == ()
    assert calls == [False]


def test_ruling_p_a_song_released_before_the_late_edition_has_no_late_edition() -> None:
    edition = _release(
        "Shake Your Money Maker", "2003-02-26", credit="The Black Crowes", group="group-crowes",
        group_date="1990-01-24",
    )  # fmt: skip
    recording = _recording(1, "Hard to Handle", "The Black Crowes", edition)
    single = _release("Hard to Handle", "1990-03", "Single", credit="The Black Crowes")
    later = _release("Greatest Hits 1990-1999", "2000", "Compilation", credit="The Black Crowes")
    untagged: Any = SimpleNamespace(date=None)

    assert not _song_released_no_later(untagged, recording, edition, ())
    # Another recording's single of the song came out before the edition.
    assert _song_released_no_later(
        untagged, recording, edition, (("r2", "Hard to Handle", "The Black Crowes", single),)
    )
    # A later collection does not refute it; the file's own album dated earlier does.
    collection = (("r3", "Hard to Handle", "The Black Crowes", replace(later, date="2010")),)
    assert not _song_released_no_later(untagged, recording, edition, collection)
    assert _song_released_no_later(SimpleNamespace(date="2001"), recording, edition, collection)  # type: ignore[arg-type]
    assert not _song_released_no_later(SimpleNamespace(date="2005"), recording, edition, collection)  # type: ignore[arg-type]


# ---- ruling q: a single and a soundtrack of the same day -----------------------------------------


def _colors(single: str = "1988-04-26", soundtrack: str = "1988-04-26") -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "Colors",
            "Ice-T",
            _release("Colors", single, primary="Single", credit="Ice-T", group="group-single"),
            _release("Colors", soundtrack, "Soundtrack", credit=VARIOUS_ARTISTS),
        )
    )


def _research_colors(catalog: _Catalog, policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research(
        catalog,
        title="Colors",
        artist="Ice-T",
        album="MTV The First 1000 Years: Hip-Hop",
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )


def test_ruling_q_a_single_of_the_soundtracks_day_counts_first() -> None:
    candidates = _research_colors(_colors())

    assert [item.album for item in candidates] == ["Colors (single)"] or [
        item.album for item in candidates
    ] == ["Colors"]
    (single,) = candidates
    assert single.album_artist is None
    assert ORIGINAL_SINGLE_MARKER in single.query_summary
    assert SAME_DAY_SINGLE_FIRST_MARKER in single.query_summary
    assert SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER not in single.query_summary
    assert VA_ORIGINAL_MARKER not in single.query_summary


def test_ruling_q_under_the_soundtrack_choice_the_soundtrack_leads() -> None:
    candidates = _research_colors(
        _colors(), AlbumChoicePolicy(same_day_single_soundtrack="soundtrack")
    )

    first = candidates[0]
    assert (first.album, first.album_artist) == ("Colors", VARIOUS_ARTISTS)
    assert VA_ORIGINAL_MARKER in first.query_summary
    assert SAME_DAY_SOUNDTRACK_FIRST_MARKER in first.query_summary
    assert SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER not in first.query_summary


def test_ruling_q_under_the_review_choice_both_wait_for_review() -> None:
    candidates = _research_colors(_colors(), AlbumChoicePolicy(same_day_single_soundtrack="review"))

    assert len(candidates) == 2
    assert candidates[0].album_artist == VARIOUS_ARTISTS
    for candidate in candidates:
        assert SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER in candidate.query_summary


def test_ruling_q_a_tie_only_to_the_month_still_waits_for_review() -> None:
    # 0.7.90 (ruling al): under album_choice_unordered_single_soundtrack=review (the default gives
    # the soundtrack, test_v0790a_curation_rules.py).
    candidates = _research_colors(
        _colors(single="1988-04"), AlbumChoicePolicy(unordered_single_soundtrack="review")
    )

    assert len(candidates) == 2
    for candidate in candidates:
        assert SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER in candidate.query_summary
        assert SAME_DAY_SINGLE_FIRST_MARKER not in candidate.query_summary


def test_ruling_q_orders_by_full_dates_only() -> None:
    def order(single: str, soundtrack: str) -> str | None:
        catalog = _colors(single=single, soundtrack=soundtrack)
        (recording,) = catalog.recordings.values()
        inventory = SimpleNamespace(title="Colors", artist="Ice-T")
        return _single_soundtrack_order(
            inventory,  # type: ignore[arg-type]
            (recording.releases[0],),
            recording,
            [],
            1988,
        )

    assert order("1988-04-26", "1988-04-26") == "same_day"
    assert order("1988-04", "1988-04-26") == "unordered"
    assert order("1988-04-25", "1988-04-26") == "single_first"
    assert order("1988-04-27", "1988-04-26") == "soundtrack_first"


# ---- ruling r: the act's album years after the single --------------------------------------------


def _jingle_bell_rock() -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "Jingle Bell Rock",
            "Bobby Helms",
            _release(
                "Jingle Bell Rock / Captain Santa Claus (and His Reindeer Space Patrol)",
                "1957",
                primary="Single",
                credit="Bobby Helms",
            ),
            _release("Jingle Bell Rock", "1970", credit="Bobby Helms", group="group-1970"),
        )
    )


def test_ruling_r_keeps_the_single_when_the_album_came_much_later() -> None:
    candidates = _research(
        _jingle_bell_rock(), title="Jingle Bell Rock", artist="Bobby Helms",
        album="The Best of Christmas",
    )  # fmt: skip

    first = candidates[0]
    assert first.album.startswith("Jingle Bell Rock / Captain Santa Claus")
    assert first.original_release_date == "1957"
    assert SINGLE_KEPT_OVER_LATER_ALBUM_MARKER in first.query_summary
    assert ORIGINAL_SINGLE_MARKER in first.query_summary
    assert all(item.original_release_date != "1970" for item in candidates)


def test_ruling_r_under_the_later_album_choice_the_album_waits_for_review() -> None:
    candidates = _research(
        _jingle_bell_rock(), title="Jingle Bell Rock", artist="Bobby Helms",
        album="The Best of Christmas",
        policy=AlbumChoicePolicy(single_much_later_album="later_album"),
    )  # fmt: skip

    first = candidates[0]
    assert (first.album, first.original_release_date) == ("Jingle Bell Rock", "1970")
    assert SINGLE_MUCH_LATER_ALBUM_MARKER in first.query_summary


def test_ruling_r_boundary_is_the_much_later_album_years() -> None:
    single = _release("Song", "1957", primary="Single", credit="Act")
    within = _release("Album", "1962", credit="Act")
    beyond = _release("Album", "1963", credit="Act")
    for album, plausible in ((within, True), (beyond, False)):
        assert (
            is_chronologically_plausible_original_album(
                album, releases=(single, album), recording_artist="Act"
            )
            is plausible
        )
        # The 0.7.73 rule (later_album) and Identification take either.
        assert is_chronologically_plausible_original_album(
            album, releases=(single, album), recording_artist="Act",
            policy=IDENTIFICATION_ALBUM_CHOICE_POLICY,
        )  # fmt: skip
    wider = AlbumChoicePolicy(much_later_album_years=6)
    assert is_chronologically_plausible_original_album(
        beyond, releases=(single, beyond), recording_artist="Act", policy=wider
    )


# ---- ruling s: the singer's band's release -------------------------------------------------------


def _bother() -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "Bother",
            "Corey Taylor",
            _release("Bother", "2002", primary="Single", credit="Stone Sour", group="group-bs"),
            _release(
                "Spider-Man: Music From and Inspired By", "2002-04-30", "Soundtrack",
                credit=VARIOUS_ARTISTS,
            ),
            _release("Stone Sour", "2002-08-19", credit="Stone Sour", group="group-ss"),
        )
    )  # fmt: skip


def _research_bother(
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY, bands: _Bands | None = None
) -> list[Any]:
    return _research(
        _bother(),
        title="Bother",
        artist="Corey Taylor",
        album="Spider-Man: Music From and Inspired By",
        policy=policy,
        bands=bands if bands is not None else _Bands("Stone Sour"),
    )


def test_ruling_s_credits_the_band_on_its_album() -> None:
    bands = _Bands("Stone Sour")
    candidates = _research_bother(bands=bands)

    first = candidates[0]
    assert (first.artist, first.album, first.album_artist) == (
        "Stone Sour",
        "Stone Sour",
        "Stone Sour",
    )
    assert BAND_RELEASE_MARKER in first.query_summary
    assert bands.asked  # one membership lookup for the singer


def test_ruling_s_singer_name_keeps_the_singer_on_the_bands_album() -> None:
    first = _research_bother(AlbumChoicePolicy(band_credit="singer_name"))[0]

    assert (first.artist, first.album, first.album_artist) == (
        "Corey Taylor",
        "Stone Sour",
        "Stone Sour",
    )
    assert BAND_RELEASE_MARKER in first.query_summary


def test_ruling_s_off_or_an_unknown_membership_keeps_the_soundtrack() -> None:
    bands = _Bands("Stone Sour")
    off = _research_bother(AlbumChoicePolicy(band_credit="off"), bands=bands)
    unknown = _research_bother(bands=_Bands())

    for candidates in (off, unknown):
        first = candidates[0]
        assert first.album == "Spider-Man: Music From and Inspired By"
        assert first.album_artist == VARIOUS_ARTISTS
        assert all(BAND_RELEASE_MARKER not in item.query_summary for item in candidates)
    assert bands.asked == []  # off makes no lookup


def test_ruling_s_the_bands_own_recording_is_its_single() -> None:
    """#306: Van Morrison's recording is only on his best-of; Them's 1964 single is found."""

    catalog = _Catalog(
        _recording(
            1, "Baby Please Don't Go", "Van Morrison",
            _release("The Best of Van Morrison", "1990-01", "Compilation", credit="Van Morrison"),
        ),
        _recording(
            2, "Baby, Please Don't Go", "Them",
            _release("Baby, Please Don't Go", "1964-11-06", primary="Single", credit="Them"),
        ),
    )  # fmt: skip
    candidates = _research(
        catalog, title="Baby Please Don't Go", artist="Van Morrison",
        album="The Best of Van Morrison", album_artist="Van Morrison", bands=_Bands("Them"),
    )  # fmt: skip

    first = candidates[0]
    assert (first.artist, first.album, first.album_artist) == (
        "Them",
        "Baby, Please Don't Go",
        "Them",
    )
    assert (first.original_release_date or "").startswith("1964")
    assert BAND_RELEASE_MARKER in first.query_summary


def test_ruling_s_band_releases_count_as_the_singers_for_the_ranking() -> None:
    recording = _bother().recordings["11111111-0000-4000-8784-000000000001"]
    singer = _SingerBands("Corey Taylor", "x", (BandMembership("b", "Stone Sour"),))

    moved, releases = _with_band_releases(
        [(recording, TrackCue("Bother", "Corey Taylor", "tags"), SimpleNamespace(), 0.9)],  # type: ignore[list-item]
        singer,
        AlbumChoicePolicy(),
    )

    credits = {release.title: release.artist_credit for release in moved[0][0].releases}
    assert credits["Stone Sour"] == "Corey Taylor"
    assert credits["Spider-Man: Music From and Inspired By"] == VARIOUS_ARTISTS
    assert set(releases.values()) == {"Stone Sour"}
    proposal = _proposal(
        "Stone Sour",
        "2002-08-19",
        title="Bother",
        artist="Corey Taylor",
        release_id=next(iter(releases)),
    )
    credited = _with_band_credit(proposal, releases, AlbumChoicePolicy())
    assert (credited.artist, credited.album_artist) == ("Stone Sour", "Stone Sour")
    assert _with_band_releases([], singer, AlbumChoicePolicy(band_credit="off")) == ([], {})


def test_ruling_s_the_membership_lookup_reads_member_of_band_forward_only() -> None:
    payload = {
        "id": "4b0d7a1c-1111-4111-8111-111111111111",
        "relations": [
            {
                "type": "member of band",
                "direction": "forward",
                "target-type": "artist",
                "artist": {"id": "5c0d7a1c-1111-4111-8111-111111111111", "name": "Them"},
            },
            {
                "type": "member of band",
                "direction": "backward",
                "target-type": "artist",
                "artist": {"id": "6c0d7a1c-1111-4111-8111-111111111111", "name": "A Member"},
            },
            {
                "type": "collaboration",
                "direction": "forward",
                "target-type": "artist",
                "artist": {"id": "7c0d7a1c-1111-4111-8111-111111111111", "name": "Other"},
            },
        ],
    }

    bands = parse_band_memberships("4b0d7a1c-1111-4111-8111-111111111111", payload, _NOW)

    assert bands.names() == ("Them",)


# ---- ruling u: a duet whose primary artist has no album ------------------------------------------


def _duet() -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "Don't Let the Sun Go Down on Me",
            "George Michael & Elton John",
            _release(
                "Don't Let the Sun Go Down on Me", "1991-11-25", primary="Single",
                credit="George Michael & Elton John", group="group-duet-single",
            ),
            _release("Duets", "1993-11", credit="Elton John", group="group-duets"),
            names=("George Michael", "Elton John"),
        )
    )  # fmt: skip


def _research_duet(policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY) -> list[Any]:
    return _research(
        _duet(), title="Don't Let the Sun Go Down on Me",
        artist="George Michael & Elton John", album="Love Songs", album_artist=None,
        policy=policy,
    )  # fmt: skip


def test_ruling_u_takes_the_second_artists_album_as_its_album_artist() -> None:
    first = _research_duet()[0]

    assert (first.album, first.album_artist) == ("Duets", "Elton John")
    assert DUET_SECOND_ARTIST_ALBUM_MARKER in first.query_summary


def test_ruling_u_duet_single_takes_the_duets_single() -> None:
    first = _research_duet(AlbumChoicePolicy(duet_without_primary_album="duet_single"))[0]

    assert first.album == "Don't Let the Sun Go Down on Me"
    assert first.album_artist is None


def test_ruling_u_review_offers_the_album_for_review() -> None:
    first = _research_duet(AlbumChoicePolicy(duet_without_primary_album="review"))[0]

    assert first.album == "Duets"
    assert DUET_SECOND_ARTIST_REVIEW_MARKER in first.query_summary
    # 0.7.94 (A7): the release's own credit is the album artist of the duet's artist album.
    assert first.album_artist == "Elton John"
    old = _research_duet(
        AlbumChoicePolicy(duet_without_primary_album="review", joint_track_credit="track_credit")
    )[0]
    assert old.album_artist is None


def test_ruling_u_ruling_b_answers_when_the_primary_artist_has_an_album() -> None:
    catalog = _duet()
    (recording,) = catalog.recordings.values()
    with_primary = replace(
        recording,
        releases=(
            *recording.releases,
            _release("Listen Without Prejudice", "1990", credit="George Michael"),
        ),
    )
    item = (with_primary, TrackCue("x", "y", "tags"), SimpleNamespace(), 0.9)

    assert _duet_second_artist_release_ids([item], AlbumChoicePolicy()) == {}  # type: ignore[list-item]
    assert (
        _duet_second_artist_release_ids(
            [(recording, *item[1:])],  # type: ignore[list-item]
            AlbumChoicePolicy(duet_album="earliest_album"),
        )
        == {}
    )


# ---- ruling v: a longer take first released later ------------------------------------------------


def _itunes(album: str, date: str, seconds: float) -> WikidataOriginalAlbumMatch:
    return WikidataOriginalAlbumMatch(
        song_entity_id="itunes-track-1",
        title="I Heard It Through the Grapevine",
        artist="Marvin Gaye",
        album_entity_id="itunes-collection-2",
        album=album,
        musicbrainz_release_group_id=None,
        retrieved_at=_NOW,
        from_cache=True,
        release_date=date,
        provider_key="itunes",
        provider_name="Apple Music catalog",
        provider_url="https://music.apple.com/x",
        duration_ms=int(seconds * 1000),
        collection_verified=True,
    )


def test_ruling_v_a_shorter_takes_album_is_not_the_longer_takes() -> None:
    big_chill = _release(
        "The Big Chill", "1983-09", "Soundtrack", "Compilation", credit=VARIOUS_ARTISTS
    )
    take = _recording(1, "I Heard It Through the Grapevine", "Marvin Gaye", big_chill)
    inventory = SimpleNamespace(
        title="I Heard It Through the Grapevine",
        artist="Marvin Gaye",
        duration_seconds=240.0,
        fingerprint_duration_seconds=None,
        path=Path("Marvin Gaye - I Heard It Through the Grapevine.mp3"),
    )
    recordings = [(take, TrackCue("x", "y", "tags"), SimpleNamespace(), 0.99)]
    matches = (_itunes("In the Groove", "1968-08-26", 196.6),)

    albums, takes = _shorter_take_catalog_albums(
        inventory,  # type: ignore[arg-type]
        recordings,  # type: ignore[arg-type]
        matches,
        frozenset({take.recording_id}),
        AlbumChoicePolicy(),
    )
    assert albums == frozenset({"in the groove"})
    assert takes == frozenset({take.recording_id})
    # The album's own track at the file's length is the file's take; a longer one makes the file
    # an edit, which takes its parent album.
    for other in (_itunes("In the Groove", "1968-08-26", 238.0),
                  _itunes("In the Groove", "1968-08-26", 300.0)):  # fmt: skip
        assert _shorter_take_catalog_albums(
            inventory, recordings, (*matches, other), frozenset({take.recording_id}),  # type: ignore[arg-type]
            AlbumChoicePolicy(),
        ) == (frozenset(), frozenset())  # fmt: skip


def test_ruling_v_research_proposes_the_takes_own_first_release() -> None:
    big_chill = _release(
        "The Big Chill", "1983-09", "Soundtrack", "Compilation", credit=VARIOUS_ARTISTS
    )
    take = _recording(1, "I Heard It Through the Grapevine", "Marvin Gaye", big_chill)
    with temporary_inventory() as (folder, factory):
        path = folder / "Marvin Gaye - I Heard It Through the Grapevine.mp3"
        with factory() as session:
            repository = InventoryRepository(session)
            repository.upsert_discovered_file(
                path=path, size_bytes=4096, modified_time_ns=1, status="ok"
            )
            repository.mark_inspected(
                path=path, status="ok", error_message=None,
                title="I Heard It Through the Grapevine",
                artist="Marvin Gaye", album="The Big Chill", album_artist="Various Artists",
                track_number=1, track_total=12, disc_number=None, disc_total=None, year=None,
                date=None, genre=None, artwork_count=1, duration_seconds=240.0, bitrate=192000,
                sample_rate=44100, channels=2,
            )  # fmt: skip
            session.commit()
            inventory = repository.get_by_path(path)
        assert inventory is not None
        hit = MusicBrainzSearchHit(
            take.recording_id, take.title, take.artist_credit, 240_000, 1.0, _NOW, False
        )
        matches = (_itunes("In the Groove", "1968-08-26", 196.6),)

        def proposals(policy: AlbumChoicePolicy) -> tuple[CandidateProposal, ...]:
            return DeepResearchService(
                session_factory=factory,
                musicbrainz=_Catalog(take),
                now=lambda: _NOW,
                album_choice_policy=policy,
            )._proposals(
                inventory,
                [(take, TrackCue(take.title, "Marvin Gaye", "current tags"), hit, 0.99)],
                matches,
                catalogs_consulted=True,
                fingerprint_leads=frozenset({take.recording_id}),
            )

        own = proposals(AlbumChoicePolicy())
        assert own and own[0].album == "The Big Chill"
        assert LONGER_TAKE_MARKER in own[0].query_summary
        assert all(item.album != "In the Groove" for item in own)
        song_album = proposals(AlbumChoicePolicy(longer_take="song_album"))
        assert song_album and song_album[0].album == "In the Groove"


# ---- ruling w: a remix on the act's hits collection ----------------------------------------------


def _remix_recordings() -> list[Any]:
    collection = _release("The 20 Greatest Hits", "1988", "Compilation", credit="The Four Seasons")
    remix = _recording(
        1, "December, 1963 (Oh, What a Night) ('88 remix)", "The Four Seasons", collection
    )
    return [(remix, TrackCue("x", "y", "tags"), SimpleNamespace(), 0.97)]


def _remix_inventory() -> Any:
    return SimpleNamespace(
        title="December, 1963 (Oh, What a Night)",
        artist="The Four Seasons",
        album="Pop Rock Hits",
        album_artist="Various Artists",
        duration_seconds=240.0,
        fingerprint_duration_seconds=None,
        path=Path("The Four Seasons - December, 1963 (Oh, What a Night).mp3"),
        date=None,
        year=None,
    )


def test_ruling_w_a_remix_takes_the_collection_it_was_first_released_on() -> None:
    recordings = _remix_recordings()
    leads = frozenset({recordings[0][0].recording_id})
    assert _is_remix_recording(_remix_inventory(), recordings[0][0])

    (taken,) = _collection_new_recording_candidates(
        _remix_inventory(), recordings, leads, policy=AlbumChoicePolicy(),
        featured_artist_policy="primary_only", featured_artist_join_style="feat.",
    )  # fmt: skip
    proposal = taken[2]
    assert proposal.album == "The 20 Greatest Hits"
    assert COLLECTION_NEW_RECORDING_MARKER in proposal.query_summary
    assert COLLECTION_REMIX_MARKER in proposal.query_summary
    assert not _collection_new_recording_candidates(
        _remix_inventory(), recordings, leads,
        policy=AlbumChoicePolicy(collection_remix="original_album"),
        featured_artist_policy="primary_only", featured_artist_join_style="feat.",
    )  # fmt: skip
    # A remix is never a brand-new song of the collection (ruling c).
    assert not _hits_collection_debut_candidates(
        _remix_inventory(), recordings, (), policy=AlbumChoicePolicy(),
        featured_artist_policy="primary_only", featured_artist_join_style="feat.",
    )  # fmt: skip


# ---- ruling y: a soundtrack of a singer and a composer -------------------------------------------


def _horseman(track_artist: str, names: tuple[str, ...]) -> tuple[MusicBrainzRecording, Any]:
    soundtrack = _release(
        "The Electric Horseman", "1979", "Soundtrack", credit=" & ".join(names), names=names
    )
    return _recording(1, "Song", track_artist, soundtrack), soundtrack


@pytest.mark.parametrize("track_artist", ["Willie Nelson", "Dave Grusin"])
def test_ruling_y_each_track_takes_its_own_act(track_artist: str) -> None:
    recording, soundtrack = _horseman(track_artist, ("Willie Nelson", "Dave Grusin"))

    artist, _note, markers = _soundtrack_album_artist(recording, soundtrack, AlbumChoicePolicy())
    assert artist == track_artist
    assert SPLIT_SOUNDTRACK_MARKER in markers
    various, _note, markers = _soundtrack_album_artist(
        recording, soundtrack, AlbumChoicePolicy(split_soundtrack="various_artists")
    )
    assert various == VARIOUS_ARTISTS
    assert SPLIT_SOUNDTRACK_MARKER not in markers


def test_ruling_y_three_names_stay_ruling_hs() -> None:
    recording, soundtrack = _horseman(
        "Ryuichi Sakamoto", ("Ryuichi Sakamoto", "David Byrne", "Cong Su")
    )

    artist, _note, markers = _soundtrack_album_artist(recording, soundtrack, AlbumChoicePolicy())
    assert artist == VARIOUS_ARTISTS
    assert SPLIT_SOUNDTRACK_MARKER not in markers


# ---- ruling z: an EP that repackages earlier releases --------------------------------------------


def _edition(date: str, *firsts: str | None) -> MusicBrainzEdition:
    return MusicBrainzEdition(
        "ep-release",
        date,
        "GB",
        1,
        tuple(
            MusicBrainzEditionTrack(1, len(firsts), index, f"Track {index}", f"r{index}", first)
            for index, first in enumerate(firsts, start=1)
        ),
    )


def test_ruling_z_an_ep_of_earlier_releases_repackages_them() -> None:
    assert _tracklist_repackages_earlier((_edition("1963-11", "1963-10", "1962", "1961-05"),))
    # A new recording on it (first released with the EP), or an unknown date, is not judged so.
    assert not _tracklist_repackages_earlier((_edition("1963-11", "1963-10", "1963-11"),))
    assert not _tracklist_repackages_earlier((_edition("1963-11", "1963-10", None),))
    assert not _tracklist_repackages_earlier((_edition("1963-11", "1963-10"),))


def test_ruling_z_a_repackaging_ep_is_no_later_album_of_the_single() -> None:
    """Ruling o's EP counts only with new recordings; a repackage keeps the single."""

    single = _release("Sea of Love", "1984-08", primary="Single", credit="The Honeydrippers")
    ep = _release(
        "Volume One", "1984-11", primary="EP", credit="The Honeydrippers", group="group-ep"
    )
    recording = _recording(1, "Sea of Love", "The Honeydrippers", single, ep)
    repackage = _Catalog(
        recording, editions={"group-ep": (_edition("1984-11", "1984-08", "1984-08"),)}
    )
    new = _Catalog(recording, editions={"group-ep": (_edition("1984-11", "1984-08", "1984-11"),)})

    def first(catalog: _Catalog, policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY) -> Any:
        return _research(
            catalog, title="Sea of Love", artist="The Honeydrippers", album="Hits",
            policy=policy,
        )[0]  # fmt: skip

    assert first(repackage).album == "Sea of Love"
    assert first(new).album == "Volume One"
    assert first(repackage, AlbumChoicePolicy(repackage_release="album")).album == "Volume One"
