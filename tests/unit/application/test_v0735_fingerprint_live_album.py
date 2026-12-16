"""v0.7.35: the fingerprint's own recording on the file's live album outranks a weaker match.

Example: The Moody Blues "The Voice" tagged "A Night At Red Rocks" (1993-03-09, track
8 of 15, 328.1 s) went strong/full for the studio "Long Distance Voyager" (1981; recording a05c5058,
316.6 s, +11.5 s inside the 25.3 s tolerance). The 0.7.33 tagged-live check never searched: the
file's AcoustID fingerprint names the concert recording c57eab89 (328.4 s, only on "A Night at Red
Rocks", typed Live) with score 1.0, and the studio recording only through a weaker match (0.974)
that lists both. Both were fingerprint leads; research opened the studio one first (it has an album
hint), stopped at its album, and the check spends its album search only when an opened recording of
the act is not one the fingerprint names, so the studio proposal counted as confirmed by the
fingerprint. MusicBrainz titles the group "A Night at Red Rocks", exactly the tags' album.

Catalog data is synthetic and shaped like the production cache; no provider is contacted.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.deep_research_service import (
    DeepResearchService,
    fingerprint_live_album_score,
)
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    ALBUM_CHOICE_POLICY_MARKER,
    LIVE_SOURCE_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    TAGGED_LIVE_ALBUM_POLICY_MARKER,
)
from beatneat.automation.service import _full_auto_candidate_has_canonical_original_release
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateRecord
from beatneat.providers.musicbrainz import (
    MusicBrainzAlbumSearchHit,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)

_NOW = datetime(2026, 10, 1, tzinfo=UTC)
_MOODIES = "The Moody Blues"
_RED_ROCKS = "A Night at Red Rocks"
_LDV = "Long Distance Voyager"
_STUDIO_ID = "a05c5058-aed6-45c1-a7a4-a0d57025b280"
_LIVE_ID = "c57eab89-05bc-4620-8e50-7d1be0f36915"


def _release(
    release_id: str,
    title: str,
    date: str,
    *,
    group: str,
    group_title: str | None = None,
    secondary: tuple[str, ...] = (),
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id, title, date, "US", "Official", group, group_title or title, date, secondary,
        "Album", _MOODIES,
    )  # fmt: skip


def _recording(
    recording_id: str, *releases: MusicBrainzRelease, length_ms: int, title: str = "The Voice"
) -> MusicBrainzRecording:
    return MusicBrainzRecording(recording_id, title, _MOODIES, length_ms, releases, _NOW, False)


_STUDIO = _recording(
    _STUDIO_ID,
    _release("563075e0-f81f-4c40-8c45-2257489d5a9a", _LDV, "1981-05-15",
             group="82114846-169c-3907-bba3-ddd22db508ec"),
    _release("0e0e0e0e-0000-4000-8000-000000000001", "Greatest Hits", "1989-11-21",
             group="greatest-hits", secondary=("Compilation",)),
    length_ms=316_560,
)  # fmt: skip
_RED_ROCKS_RELEASE = _release(
    "829bf946-e2b6-4aaa-9b3d-7c080946a987", _RED_ROCKS, "1993-03-09",
    group="3b0f8579-f219-33c8-8443-18cf90e03a2e", secondary=("Live",),
)  # fmt: skip
_LIVE = _recording(_LIVE_ID, _RED_ROCKS_RELEASE, length_ms=328_360)


class _Catalog:
    """MusicBrainz stand-in: search answers ``hits``; a recording opened is cached afterwards, as
    the gateway caches its lookups; the album search is recorded."""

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
        self.album_searches: list[tuple[str, str | None]] = []

    def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
        return self._hits

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        self.opened.append(recording_id)
        recording = self._recordings[recording_id]
        self._cached[recording_id] = recording
        return recording

    def cached_recording(self, recording_id: str) -> MusicBrainzRecording | None:
        return self._cached.get(recording_id)

    def search_album_release_groups(
        self, *, album: str, artist: str | None = None, **_kwargs: object
    ) -> tuple[MusicBrainzAlbumSearchHit, ...]:
        self.album_searches.append((album, artist))
        return ()


def _hit(recording: MusicBrainzRecording, *, hint: bool) -> MusicBrainzSearchHit:
    return MusicBrainzSearchHit(
        recording.recording_id,
        recording.title,
        recording.artist_credit,
        recording.duration_ms,
        1.0,
        _NOW,
        False,
        original_album_hint=hint,
    )


# Example: the 1.0 match names only the concert recording; the 0.974 one lists both.
_PRODUCTION_MATCHES = ((1.0, (_LIVE_ID,)), (0.974255, (_STUDIO_ID, _LIVE_ID)))


def _database(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _research(
    tmp_path: Path,
    catalog: _Catalog,
    matches: tuple[tuple[float, tuple[str, ...]], ...] = _PRODUCTION_MATCHES,
    *,
    album: str = "A Night At Red Rocks",
    album_artist: str = _MOODIES,
    seconds: float = 328.06,
) -> list[CandidateRecord]:
    path = tmp_path / "Moody Blues - The Voice-Copy(1).mp3"
    factory = _database(tmp_path)
    with factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title="The Voice", artist=_MOODIES,
            album=album, album_artist=album_artist, track_number=8, track_total=15, disc_number=1,
            disc_total=1, year=1993, date="1993-03-09", genre=None, artwork_count=1,
            duration_seconds=seconds, bitrate=192000, sample_rate=44100, channels=2,
        )  # fmt: skip
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=seconds,
            generated_at=_NOW,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="3-original-album-context",
            scoring_policy_version="conservative-v4",
            now=_NOW,
        )
        job = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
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
            final_disposition="review_required",
            summary="Long Distance Voyager",
            now=_NOW,
        )
        session.commit()
    DeepResearchService(session_factory=factory, musicbrainz=catalog, now=lambda: _NOW).identify(
        path
    )
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    return sorted(candidates, key=lambda item: item.rank)


def _production_catalog(*, cached: tuple[MusicBrainzRecording, ...] = (_LIVE,)) -> _Catalog:
    # The concert recording is cached: the AcoustID identification opened it before research.
    return _Catalog(
        (_hit(_STUDIO, hint=True), _hit(_LIVE, hint=False)), _STUDIO, _LIVE, cached=cached
    )


def test_the_voice_from_a_night_at_red_rocks_is_not_strong_for_long_distance_voyager(
    tmp_path: Path,
) -> None:
    catalog = _production_catalog()

    candidates = _research(tmp_path, catalog)

    top = candidates[0]
    assert top.album == _LDV
    assert top.provider_recording_id == _STUDIO_ID
    assert LIVE_SOURCE_MARKER in top.query_summary
    assert top.query_summary.endswith(
        f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}. {ALBUM_CHOICE_POLICY_MARKER}."
        f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
    )
    # As in production research opened only the studio recording; the concert one is read from
    # the cache and no album search is needed.
    assert catalog.opened == [_STUDIO_ID]
    assert catalog.album_searches == []
    # Not strong: Full Auto keeps the release (the live-source rule since 0.7.9).
    assert not _full_auto_candidate_has_canonical_original_release(
        top,
        current_album="A Night At Red Rocks",
        current_album_artist=_MOODIES,
        current_date="1993-03-09",
    )


@pytest.mark.parametrize(
    "matches",
    [
        # One AcoustID match names both recordings equally: the audio cannot tell them apart.
        ((1.0, (_LIVE_ID, _STUDIO_ID)),),
        # The fingerprint names the studio recording more strongly than the concert one.
        ((1.0, (_STUDIO_ID,)), (0.92, (_LIVE_ID,))),
        # It does not name the concert recording at all.
        ((1.0, (_STUDIO_ID,)),),
    ],
    ids=["tie", "studio-stronger", "studio-only"],
)
def test_a_studio_recording_the_fingerprint_names_as_strongly_is_not_marked(
    tmp_path: Path, matches: tuple[tuple[float, tuple[str, ...]], ...]
) -> None:
    candidates = _research(tmp_path, _production_catalog(), matches)

    assert candidates[0].album == _LDV
    assert LIVE_SOURCE_MARKER not in candidates[0].query_summary


def test_a_concert_recording_of_another_length_is_no_proof(tmp_path: Path) -> None:
    """The fingerprint's recording must fit the file's length (here 400 s against 328 s)."""

    longer = _recording(_LIVE_ID, _RED_ROCKS_RELEASE, length_ms=400_000)
    catalog = _Catalog(
        (_hit(_STUDIO, hint=True), _hit(longer, hint=False)), _STUDIO, longer, cached=(longer,)
    )

    candidates = _research(tmp_path, catalog)

    assert LIVE_SOURCE_MARKER not in candidates[0].query_summary


def test_a_tags_album_the_concert_recording_is_not_on_marks_nothing(tmp_path: Path) -> None:
    candidates = _research(tmp_path, _production_catalog(), album="Days of Future Passed")

    assert candidates[0].album == _LDV
    assert LIVE_SOURCE_MARKER not in candidates[0].query_summary


# ---- the score itself ----------------------------------------------------------------------------


class _Inventory:
    title = "The Voice"
    artist = _MOODIES
    album_artist = _MOODIES
    duration_seconds = 328.06
    fingerprint_duration_seconds = 328.06
    path = Path("Moody Blues - The Voice.mp3")

    def __init__(self, album: str = "A Night At Red Rocks") -> None:
        self.album = album


def _score(*recordings: MusicBrainzRecording, album: str = "A Night At Red Rocks") -> Any:
    known = {item.recording_id: item for item in recordings}
    leads = tuple((item.recording_id, 1.0 - index / 10) for index, item in enumerate(recordings))
    return fingerprint_live_album_score(_Inventory(album), leads, known.get)  # type: ignore[arg-type]


def test_the_best_recording_on_the_live_album_gives_the_score() -> None:
    assert _score(_LIVE, _STUDIO) == 1.0
    assert _score(_STUDIO, _LIVE) == 0.9


def test_the_album_group_title_or_a_trailing_qualifier_names_the_album() -> None:
    deluxe = _recording(
        _LIVE_ID,
        _release("deluxe", f"{_RED_ROCKS} With the Colorado Symphony Orchestra (Deluxe)",
                 "2003-03-04", group="3b0f8579", group_title=_RED_ROCKS, secondary=("Live",)),
        length_ms=328_360,
    )  # fmt: skip

    assert _score(deluxe) == 1.0
    assert _score(_LIVE, album="A Night at Red Rocks (Remastered)") == 1.0


def test_what_gives_no_score() -> None:
    studio_titled = _recording(
        _LIVE_ID,
        _release("same", _RED_ROCKS, "1993-03-09", group="same"),  # not typed Live
        length_ms=328_360,
    )
    another_song = _recording(_LIVE_ID, _RED_ROCKS_RELEASE, length_ms=328_360, title="Gemini Dream")

    assert _score(studio_titled) is None
    assert _score(another_song) is None
    assert _score(_STUDIO) is None
    assert _score(_LIVE, album="") is None
    # A recording the cache does not hold is not requested.
    unknown = fingerprint_live_album_score(
        _Inventory(),  # type: ignore[arg-type]
        ((_LIVE_ID, 1.0),),
        lambda _recording_id: None,
    )
    assert unknown is None
