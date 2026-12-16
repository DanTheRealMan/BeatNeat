"""v0.7.34: a fingerprint-led proposal yields to the act's earlier album on the same audio.

Example (research on v0.7.33): "Jimi Hendrix - All Along The Watchtower-Copy(1).mp3" (240.1 s, from
the 2007 compilation "Bacobens Rock Top 500") was proposed for "Hey Joe" (1975) on the catalog
route. The AcoustID identification of the file found no original album (every Jimi Hendrix-credited
recording the fingerprint names sits on compilations) and handed the file to Deep Research, which
opens at most three recordings the fingerprint names, the first in recording-ID order that agree
with the file: three compilation copies. Recording 44f896ea, which the fingerprint also names, is
The Jimi Hendrix Experience's on "Electric Ladyland" (1968-10-25); it stayed closed and, credited to
the band, would not have counted as the act's album anyway. "Hey Joe" came from Discogs (master
610855, 1975); MusicBrainz types its group a4bf9b19 as an Album without secondary types, but the
group has no date and its only release is a bootleg (no official edition). The tests use a
MusicBrainz release of that title as its stand-in.

Since 0.7.34 research reads the fingerprint's other recordings (at most four more lookups, cached
in practice) for one that carries the song on an album of the act (the same act also under another
credit, "The Jimi Hendrix Experience"), with the file's length. One that agrees with the file is
opened as a fingerprint lead, so its album is proposed first (the 0.7.23 earlier-album guard); one
credited otherwise marks a later album "the act's earlier album carries the same song v1", which
no Full Auto route writes. AcoustID identification applies the same rule across the recordings it
opened. Every case is synthetic catalog data shaped like the production cache; no provider is
contacted.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pytest

from beatneat.application.deep_research_service import DeepResearchService
from beatneat.application.identification_service import (
    IdentificationService,
    fingerprint_album_witness,
)
from beatneat.application.release_policy import (
    EARLIER_ALBUM_SAME_SONG_MARKER,
    FINGERPRINT_LEAD_SOURCE,
)
from beatneat.automation.service import _full_auto_candidate_has_canonical_original_release
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository, ProviderCacheRecord
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateRecord
from beatneat.providers.acoustid import AcoustIdLookup, AcoustIdMatch
from beatneat.providers.musicbrainz import (
    MusicBrainzGateway,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)

_NOW = datetime(2026, 10, 1, tzinfo=UTC)
_HENDRIX = "Jimi Hendrix"
_EXPERIENCE = "The Jimi Hendrix Experience"
_WATCHTOWER = "All Along the Watchtower"


def _release(
    release_id: str,
    title: str,
    date: str | None,
    *,
    artist: str,
    secondary: tuple[str, ...] = (),
    primary: str = "Album",
    status: str = "Official",
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        _uuid(f"release:{release_id}"), title, date, "GB", status, _uuid(f"group:{release_id}"),
        title, date, secondary, primary, artist,
    )  # fmt: skip


def _uuid(name: str) -> str:
    return str(uuid5(NAMESPACE_URL, name))


def _recording(
    recording_id: str,
    *releases: MusicBrainzRelease,
    title: str = _WATCHTOWER,
    artist: str = _HENDRIX,
    length_ms: int | None = 241_000,
) -> MusicBrainzRecording:
    return MusicBrainzRecording(recording_id, title, artist, length_ms, releases, _NOW, False)


# The recordings the file's fingerprint names (production ids), with their production releases;
# 245a9080's "Hey Joe" stands in for the Discogs album.
_SAMPLE_BAG = _recording(
    "147be6c5-735b-4ff2-a3f1-ca55544e3ee4",
    _release("4e07d591", "Polydor Sample Bag", "1971", artist="Various Artists",
             secondary=("Compilation",)),
    _release("d7746cf0", "South Saturn Delta", "1997-10-07", artist=_HENDRIX,
             secondary=("Compilation",)),
    length_ms=239_000,
)  # fmt: skip
_SUNSHINE = _recording(
    "191c2268-0c99-4505-b928-b588ecc42ca2",
    _release("cceeafe5", "Experience Jimi Hendrix", "2001", artist=_HENDRIX, secondary=("Live",)),
    title="Sunshine of Your Love",
    length_ms=None,
)
_HEY_JOE = _recording(
    "245a9080-4bde-4df2-b802-e423d54c3025",
    _release("hey-joe", "Hey Joe", "1975", artist=_HENDRIX),
    _release("80cf47c0", "Jimi Hendrix", "1980", artist=_HENDRIX, secondary=("Compilation",)),
)
_GUITAR_SOLOS = _recording(
    "3963ca09-7336-40d8-b39a-5a5bac9a5045",
    _release("2722b3a3", "Greatest Guitar Solos", "2005", artist=_HENDRIX,
             secondary=("Compilation",), status="Bootleg"),
    length_ms=241_182,
)  # fmt: skip
_NO_RELEASES = _recording("3ad09bfa-d752-404f-b59d-32deb64be459", length_ms=240_000)
_TRACK_BUILT = _recording(
    "403596a4-37d6-4122-80cd-89c2e3890601",
    _release("0f42549e", "The House That Track Built", "1969", artist=_EXPERIENCE,
             secondary=("Compilation",)),
    artist=_EXPERIENCE,
    length_ms=None,
)  # fmt: skip
_LADYLAND = _recording(
    "44f896ea-fba6-4471-b85b-1f3206893c7d",
    _release("19ea7a84", _WATCHTOWER, "1968", artist=_EXPERIENCE, primary="Single"),
    _release("9acb5510", "Electric Ladyland", "1968-10-25", artist=_EXPERIENCE),
    artist=_EXPERIENCE,
    length_ms=240_763,
)
_FINGERPRINT = (_SAMPLE_BAG, _SUNSHINE, _HEY_JOE, _GUITAR_SOLOS, _NO_RELEASES, _TRACK_BUILT)


# ---- the witness -----------------------------------------------------------------------------


def test_electric_ladyland_witnesses_the_song_for_jimi_hendrix() -> None:
    witness = fingerprint_album_witness(
        _LADYLAND, title=_WATCHTOWER, artist=_HENDRIX, local_seconds=240.05
    )

    assert witness is not None
    assert (witness.album, witness.date, witness.year) == ("Electric Ladyland", "1968-10-25", 1968)
    assert witness.recording_id == _LADYLAND.recording_id


@pytest.mark.parametrize(
    ("recording", "artist", "seconds"),
    [
        # Compilations, a bootleg, no release, no length: no album of the act.
        (_SAMPLE_BAG, _HENDRIX, 240.05),
        (_GUITAR_SOLOS, _HENDRIX, 240.05),
        (_NO_RELEASES, _HENDRIX, 240.05),
        (_TRACK_BUILT, _HENDRIX, 240.05),
        # Another song the fingerprint also names (an AcoustID mislink).
        (_SUNSHINE, _HENDRIX, 240.05),
        # Another act's recording of the song (Bob Dylan's is on "John Wesley Harding").
        (_LADYLAND, "Bob Dylan", 240.05),
        # Another length: 335 s is not the file's 240 s.
        (_LADYLAND, _HENDRIX, 335.0),
        (_LADYLAND, _HENDRIX, None),
    ],
)
def test_what_is_no_witness(
    recording: MusicBrainzRecording, artist: str, seconds: float | None
) -> None:
    assert (
        fingerprint_album_witness(
            recording, title=_WATCHTOWER, artist=artist, local_seconds=seconds
        )
        is None
    )


def test_another_part_of_the_song_is_no_witness() -> None:
    """Metallica "The Unforgiven II" (1997, Reload): "The Unforgiven" (1991) is another song."""

    first = _recording(
        "11000000-0000-4000-8000-000000000001",
        _release("black", "Metallica", "1991-08-12", artist="Metallica"),
        title="The Unforgiven",
        artist="Metallica",
        length_ms=387_000,
    )

    assert (
        fingerprint_album_witness(
            first, title="The Unforgiven II", artist="Metallica", local_seconds=396.0
        )
        is None
    )


def test_a_live_version_is_no_witness() -> None:
    live = _recording(
        "4ab14fcf-5a61-4e86-8fb2-8d1df591e5f4",
        _release("live", "Electric Ladyland", "1968-10-25", artist=_HENDRIX),
        title=f"{_WATCHTOWER} (Live)",
    )

    assert (
        fingerprint_album_witness(live, title=_WATCHTOWER, artist=_HENDRIX, local_seconds=240.05)
        is None
    )


# ---- Deep Research --------------------------------------------------------------------------


class _Catalog:
    """MusicBrainz stand-in: search returns ``hits``; every recording can be opened; the cache
    holds the ``cached`` ones."""

    def __init__(
        self,
        hits: tuple[MusicBrainzSearchHit, ...],
        *recordings: MusicBrainzRecording,
        cached: tuple[MusicBrainzRecording, ...] = (),
    ) -> None:
        self._hits = hits
        self._recordings = {item.recording_id: item for item in recordings}
        self._cached = {item.recording_id: item for item in cached}
        self.opened: list[str] = []

    def cached_recording(self, recording_id: str) -> MusicBrainzRecording | None:
        return self._cached.get(recording_id)

    def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
        return self._hits

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        self.opened.append(recording_id)
        return self._recordings[recording_id]


def _hit(recording: MusicBrainzRecording) -> MusicBrainzSearchHit:
    return MusicBrainzSearchHit(
        recording.recording_id,
        recording.title,
        recording.artist_credit,
        recording.duration_ms,
        1.0,
        _NOW,
        False,
    )


def _database(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _seed(
    factory: SessionFactory,
    path: Path,
    *,
    title: str,
    artist: str,
    album: str,
    date: str,
    seconds: float,
) -> int:
    with factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
            album_artist="Various Artists", track_number=1, track_total=None, disc_number=None,
            disc_total=None, year=None, date=date, genre=None, artwork_count=0,
            duration_seconds=seconds, bitrate=192000, sample_rate=44100, channels=2,
        )  # fmt: skip
        fingerprint = IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=seconds,
            generated_at=_NOW,
        )
        session.commit()
        return fingerprint.id


def _store_acoustid(
    factory: SessionFactory,
    path: Path,
    fingerprint_id: int,
    matches: tuple[tuple[float, tuple[str, ...]], ...],
) -> None:
    """The AcoustID identification's stored matches on the file's fingerprint."""

    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="3-original-album-context",
            scoring_policy_version="conservative-v4",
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
            summary="no verified original album",
            now=_NOW,
        )
        session.commit()


def _research(
    tmp_path: Path,
    catalog: _Catalog,
    matches: tuple[tuple[float, tuple[str, ...]], ...],
    *,
    title: str = "All Along The Watchtower",
    artist: str = _HENDRIX,
    album: str = "Bacobens Rock Top 500",
    date: str = "2007",
    seconds: float = 240.05,
    fingerprint_leads: str = "first_three",
) -> list[CandidateRecord]:
    """Research the file. 0.8.37 part AC2: these tests pin the witness step, which matters
    when research opens only the first three fingerprint leads (``first_three``); with every
    lead opened (``all``, the default since) the witnesses are leads already."""

    path = tmp_path / f"{artist} - {title}-Copy(1).mp3"
    factory = _database(tmp_path)
    fingerprint_id = _seed(
        factory, path, title=title, artist=artist, album=album, date=date, seconds=seconds
    )
    if matches:
        _store_acoustid(factory, path, fingerprint_id, matches)
    DeepResearchService(
        session_factory=factory,
        musicbrainz=catalog,
        now=lambda: _NOW,
        fingerprint_leads=fingerprint_leads,  # type: ignore[arg-type]
    ).identify(path)
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    return sorted(candidates, key=lambda item: item.rank)


_HENDRIX_MATCHES = (
    (1.0, tuple(item.recording_id for item in (*_FINGERPRINT, _LADYLAND))),
    (0.886043, (_LADYLAND.recording_id, "5ab394d2-07b1-45d3-b146-2845dd361d87")),
)


def test_hey_joe_yields_to_electric_ladyland(tmp_path: Path) -> None:
    catalog = _Catalog((_hit(_SAMPLE_BAG),), *_FINGERPRINT, _LADYLAND)

    candidates = _research(tmp_path, catalog, _HENDRIX_MATCHES)

    top = candidates[0]
    assert (top.album, top.original_release_date) == ("Hey Joe", "1975")
    assert FINGERPRINT_LEAD_SOURCE in top.query_summary
    assert EARLIER_ALBUM_SAME_SONG_MARKER in top.query_summary
    assert not _full_auto_candidate_has_canonical_original_release(
        top,
        current_album="Bacobens Rock Top 500",
        current_album_artist="Various Artists",
        current_date="2007",
    )
    # The band's recording is read (one of four more lookups) but cannot be proposed for the
    # file's "Jimi Hendrix" credit; the fingerprint step had stopped at three leads.
    assert _LADYLAND.recording_id in catalog.opened
    assert all(item.album != "Electric Ladyland" for item in candidates)
    assert "5ab394d2-07b1-45d3-b146-2845dd361d87" not in catalog.opened


def test_without_the_bands_recording_hey_joe_stands(tmp_path: Path) -> None:
    """The same research when the fingerprint does not name 44f896ea: nothing to hold it."""

    catalog = _Catalog((_hit(_SAMPLE_BAG),), *_FINGERPRINT)
    matches = ((1.0, tuple(item.recording_id for item in _FINGERPRINT)),)

    candidates = _research(tmp_path, catalog, matches)

    assert candidates[0].album == "Hey Joe"
    assert EARLIER_ALBUM_SAME_SONG_MARKER not in candidates[0].query_summary


# Blue Oyster Cult "Burnin' for You": the fingerprint names the 1994 re-recorded "Cult Classic"
# take and the "Fire of Unknown Origin" (1981) recording, both credited to the band.
_BOC = "Blue \N{LATIN SMALL LETTER O WITH DIAERESIS}yster Cult"
_BURNIN = "Burnin\N{RIGHT SINGLE QUOTATION MARK} for You"


def _boc(recording_id: str, *releases: MusicBrainzRelease, ms: int = 271_000) -> Any:
    return _recording(recording_id, *releases, title=_BURNIN, artist=_BOC, length_ms=ms)


_CULT_CLASSIC = _boc("0a000000-0000-4000-8000-000000000001",
                     _release("cult", "Cult Classic", "1994", artist=_BOC))  # fmt: skip
_COPIES = tuple(
    _boc(f"0b00000{index}-0000-4000-8000-000000000001",
         _release(f"copy{index}", f"Rock Hits {index}", "2001", artist="Various Artists",
                  secondary=("Compilation",)))
    for index in range(1, 3)
)  # fmt: skip
_FIRE = _boc(
    "0c000000-0000-4000-8000-000000000001",
    _release("fire", "Fire of Unknown Origin", "1981-06", artist=_BOC),
    ms=270_400,
)


def test_the_acts_album_recording_is_opened_and_proposed_first(tmp_path: Path) -> None:
    catalog = _Catalog((_hit(_CULT_CLASSIC),), _CULT_CLASSIC, *_COPIES, _FIRE)
    matches = ((1.0, tuple(item.recording_id for item in (_CULT_CLASSIC, *_COPIES, _FIRE))),)

    candidates = _research(
        tmp_path, catalog, matches, title=_BURNIN, artist=_BOC, album="Classic Rock", date="2003",
        seconds=271.0,
    )  # fmt: skip

    assert candidates[0].album == "Fire of Unknown Origin"
    assert FINGERPRINT_LEAD_SOURCE in candidates[0].query_summary
    later = next(item for item in candidates if item.album == "Cult Classic")
    assert EARLIER_ALBUM_SAME_SONG_MARKER in later.query_summary
    assert later.rank > candidates[0].rank


def test_witness_lookups_are_bounded(tmp_path: Path) -> None:
    """Four lookups beyond the fingerprint step's; the fifth unopened recording stays closed."""

    extra = tuple(
        _recording(f"fd00000{index}-0000-4000-8000-000000000001", length_ms=None)
        for index in range(1, 5)
    )
    catalog = _Catalog((_hit(_SAMPLE_BAG),), *_FINGERPRINT, *extra, _LADYLAND)
    ids = tuple(item.recording_id for item in (*_FINGERPRINT, *extra))
    matches = ((1.0, ids), (0.5, (_LADYLAND.recording_id,)))

    candidates = _research(tmp_path, catalog, matches)

    assert _LADYLAND.recording_id not in catalog.opened
    assert EARLIER_ALBUM_SAME_SONG_MARKER not in candidates[0].query_summary


def test_a_cached_recording_costs_no_request(tmp_path: Path) -> None:
    """Beyond the four requests, a recording the MusicBrainz cache holds is still read."""

    extra = tuple(
        _recording(f"fd00000{index}-0000-4000-8000-000000000001", length_ms=None)
        for index in range(1, 5)
    )
    catalog = _Catalog((_hit(_SAMPLE_BAG),), *_FINGERPRINT, *extra, cached=(_LADYLAND,))
    ids = tuple(item.recording_id for item in (*_FINGERPRINT, *extra))
    matches = ((1.0, ids), (0.5, (_LADYLAND.recording_id,)))

    candidates = _research(tmp_path, catalog, matches)

    assert _LADYLAND.recording_id not in catalog.opened
    assert EARLIER_ALBUM_SAME_SONG_MARKER in candidates[0].query_summary


def test_no_fingerprint_no_witness_lookups(tmp_path: Path) -> None:
    catalog = _Catalog((_hit(_HEY_JOE),), *_FINGERPRINT, _LADYLAND)

    candidates = _research(tmp_path, catalog, ())

    assert candidates[0].album == "Hey Joe"
    assert catalog.opened == [_HEY_JOE.recording_id]


# ---- AcoustID identification ------------------------------------------------------------------


class _AcoustId:
    def __init__(self, matches: tuple[AcoustIdMatch, ...]) -> None:
        self._matches = matches

    def lookup(self, **_kwargs: object) -> AcoustIdLookup:
        return AcoustIdLookup(matches=self._matches, retrieved_at=_NOW, from_cache=False)


_AMERICA = "America"
_SISTER = "Sister Golden Hair"
# The 2006 re-release album take the fingerprint names first, and the 1975 "Hearts" recording.
_HERE_AND_NOW = _recording(
    "0e000000-0000-4000-8000-000000000001",
    _release("here-now", "Here & Now", "2006-01-16", artist=_AMERICA),
    title=_SISTER, artist=_AMERICA, length_ms=199_000,
)  # fmt: skip
_HEARTS = _recording(
    "0f000000-0000-4000-8000-000000000001",
    _release("hearts", "Hearts", "1975-03", artist=_AMERICA),
    title=_SISTER, artist=_AMERICA, length_ms=200_500,
)  # fmt: skip


def _identify(
    tmp_path: Path,
    *recordings: MusicBrainzRecording,
    cached: tuple[MusicBrainzRecording, ...] = (),
    early_stop: bool = True,
) -> tuple[list[CandidateRecord], _Catalog]:
    path = tmp_path / f"{_AMERICA} - {_SISTER}.mp3"
    factory = _database(tmp_path)
    _seed(factory, path, title=_SISTER, artist=_AMERICA, album="Soft Rock", date="1998",
          seconds=199.0)  # fmt: skip
    matches = (
        AcoustIdMatch(_uuid("acoustid-1"), 1.0, (recordings[0].recording_id,)),
        *(AcoustIdMatch(_uuid(f"acoustid-{index}"), 0.9, (item.recording_id,))
          for index, item in enumerate(recordings[1:], start=2)),
    )  # fmt: skip
    catalog = _Catalog((), *recordings, cached=cached)
    IdentificationService(
        session_factory=factory,
        acoustid=_AcoustId(matches),
        musicbrainz=catalog,
        now=lambda: _NOW,
        # Without the early stop at the first high-confidence album both recordings are read.
        high_confidence_threshold=0.80 if early_stop else 1.0,
    ).identify(path)
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    return sorted(candidates, key=lambda item: item.rank), catalog


def test_acoustid_proposes_the_acts_earlier_album_first(tmp_path: Path) -> None:
    candidates, _catalog = _identify(tmp_path, _HERE_AND_NOW, _HEARTS, early_stop=False)

    assert candidates[0].album == "Hearts"
    assert EARLIER_ALBUM_SAME_SONG_MARKER not in candidates[0].query_summary
    later = next(item for item in candidates if item.album == "Here & Now")
    assert EARLIER_ALBUM_SAME_SONG_MARKER in later.query_summary
    assert not _full_auto_candidate_has_canonical_original_release(
        later, current_album="Soft Rock", current_album_artist="Various Artists",
        current_date="1998",
    )  # fmt: skip


def test_after_an_early_stop_a_cached_recording_still_holds_the_later_album(
    tmp_path: Path,
) -> None:
    """The lookups stop at "Here & Now"; the cache holds the "Hearts" recording: no request."""

    candidates, catalog = _identify(tmp_path, _HERE_AND_NOW, _HEARTS, cached=(_HEARTS,))

    assert catalog.opened == [_HERE_AND_NOW.recording_id]
    assert candidates[0].album == "Here & Now"
    assert EARLIER_ALBUM_SAME_SONG_MARKER in candidates[0].query_summary


def test_after_an_early_stop_nothing_uncached_is_requested(tmp_path: Path) -> None:
    candidates, catalog = _identify(tmp_path, _HERE_AND_NOW, _HEARTS)

    assert catalog.opened == [_HERE_AND_NOW.recording_id]
    assert candidates[0].album == "Here & Now"
    assert EARLIER_ALBUM_SAME_SONG_MARKER not in candidates[0].query_summary


def test_acoustid_without_an_earlier_album_of_the_act_is_unchanged(tmp_path: Path) -> None:
    cover = _recording(
        "10000000-0000-4000-8000-000000000001",
        _release("cover", "Hearts", "1975-03", artist="Bananarama"),
        title=_SISTER, artist="Bananarama", length_ms=199_200,
    )  # fmt: skip

    candidates, _catalog = _identify(tmp_path, _HERE_AND_NOW, cover, early_stop=False)

    assert candidates[0].album == "Here & Now"
    assert EARLIER_ALBUM_SAME_SONG_MARKER not in candidates[0].query_summary


# ---- the cache-only read ---------------------------------------------------------------------


class _NoHttp:
    requests_per_second = 1.0

    def request_json(self, request: object) -> dict[str, object]:
        raise AssertionError(f"no request expected: {request}")


class _Cache:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ProviderCacheRecord] = {}

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None:
        del now
        return self.records.get((provider, key))

    def upsert(self, **_kwargs: object) -> ProviderCacheRecord:
        raise AssertionError("the cache-only read writes nothing")


def test_the_gateway_reads_a_cached_recording_without_a_request() -> None:
    """The production cache entry of 44f896ea, shortened to Electric Ladyland."""

    cache = _Cache()
    gateway = MusicBrainzGateway(http_client=_NoHttp(), cache=cache, now=lambda: _NOW)  # type: ignore[arg-type]
    recording_id = _LADYLAND.recording_id

    assert gateway.cached_recording(recording_id) is None

    cache.records[("musicbrainz", f"recording:normalized-v7:{recording_id}")] = ProviderCacheRecord(
        provider="musicbrainz",
        key=f"recording:normalized-v7:{recording_id}",
        payload={
            "artist-credit": [{"name": _EXPERIENCE}],
            "artist-identities": [],
            "genres": [],
            "id": recording_id,
            "length": 240763,
            "title": _WATCHTOWER,
            "releases": [
                {
                    "artist-credit": [{"name": _EXPERIENCE}],
                    "country": "GB",
                    "date": "1968-10-25",
                    "id": "9acb5510-0170-3ae1-8c41-381a85fcb6cd",
                    "release-group": {
                        "first-release-date": "1968-10-25",
                        "id": "47ba2d59-5544-34a4-b108-dc08c0956298",
                        "primary-type": "Album",
                        "secondary-types": [],
                        "title": "Electric Ladyland",
                    },
                    "status": "Official",
                    "title": "Electric Ladyland",
                }
            ],
        },
        retrieved_at=_NOW,
        expires_at=None,
    )

    cached = gateway.cached_recording(recording_id)

    assert cached is not None and cached.from_cache
    assert (cached.artist_credit, cached.duration_ms) == (_EXPERIENCE, 240763)
    witness = fingerprint_album_witness(
        cached, title=_WATCHTOWER, artist=_HENDRIX, local_seconds=240.05
    )
    assert witness is not None and witness.album == "Electric Ladyland"


def test_every_fingerprint_lead_is_opened_for_the_album_rules(tmp_path: Path) -> None:
    """0.8.37 part AC2 (research_fingerprint_leads = all): the fingerprint's fourth recording,
    the one on Electric Ladyland, is opened as a lead itself, with the three compilation copies,
    so its album reaches the album-choice rules without the witness step."""

    catalog = _Catalog((_hit(_SAMPLE_BAG),), *_FINGERPRINT, _LADYLAND)
    matches = ((1.0, tuple(item.recording_id for item in (*_FINGERPRINT, _LADYLAND))),)

    candidates = _research(tmp_path, catalog, matches, fingerprint_leads="all")

    assert _LADYLAND.recording_id in catalog.opened
    assert set(item.recording_id for item in _FINGERPRINT) <= set(catalog.opened)
    assert any(FINGERPRINT_LEAD_SOURCE in item.query_summary for item in candidates)
