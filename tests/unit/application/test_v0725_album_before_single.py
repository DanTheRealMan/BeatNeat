"""v0.7.25 album-before-single guard (resolver 24) from a review of research proposals.

Research on v0.7.23/v0.7.24 proposed "The Little Adventures of The Chordettes" (MusicBrainz:
1950-03-10) for The Chordettes' "Lollipop" (#581, #583; strong, full route) and "Just Between You
and Me" (#582). "Lollipop" was a 1958 single. The production cache shows the release: a 55-track
single-disc collection, the only release of its group, no country, linked to recordings of songs
from 1954 to 1961 ("Mr. Sandman", "Lay Down Your Arms", "Zorro", "Never on a Sunday"). It is a
later digital collection carrying a wrong date, not the songs' original album. Its date also made
"Never on Sunday" (1959) "materially later" than the song's first release. Every case is synthetic
catalog data shaped like the production cache; no provider is contacted.
"""

from __future__ import annotations

import dataclasses
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.application.library_processing as processing
from beatneat.application import deep_research_service as research
from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    album_before_single_may_change,
    settled_deep_research_resolver_versions,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    ALBUM_BEFORE_SINGLE_MAXIMUM_YEARS,
    ALBUM_BEFORE_SINGLE_POLICY_MARKER,
    ALBUM_BEFORE_SINGLE_YEARS,
    ALBUM_CHOICE_POLICY_MARKER,
    ALBUM_PREDATES_SINGLE_MARKER,
    EARLIER_ALBUM_GUARDS_POLICY_MARKER,
    EARLIER_ALBUM_SAME_SONG_MARKER,
    HITS_COLLECTION_POLICY_MARKER,
    LATER_ALBUM_GUARDS_POLICY_MARKER,
    MATERIALLY_LATER_ALBUM_MARKER,
    OFFICIAL_FIRST_RELEASE_POLICY_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    ORIGINAL_SINGLE_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    SAME_YEAR_ALBUM_POLICY_MARKER,
    STANDARD_EDITION_BONUS_POLICY_MARKER,
    TAGGED_LIVE_ALBUM_POLICY_MARKER,
    VA_ORIGINAL_MARKER,
)
from beatneat.automation.service import (
    _catalog_album_evidence_is_sufficient,
    _full_auto_candidate_has_canonical_original_release,
    _full_auto_same_album_original_date,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateRecord
from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.providers.musicbrainz import (
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)


def _album_choice_ran(candidates: Any) -> list[Any]:
    """These saved proposals ran resolver 29's album-choice rules (0.7.73), which would research
    a VA original, a soundtrack debut or a bonus track among others once more
    (``album_choice_rules_may_change``, test_v0773_album_choice_rules.py)."""

    stamped: list[Any] = []
    for candidate in candidates:
        summary = (
            f"{candidate.query_summary} {ALBUM_CHOICE_POLICY_MARKER}."
            f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
        )
        if dataclasses.is_dataclass(candidate) and not isinstance(candidate, type):
            stamped.append(dataclasses.replace(candidate, query_summary=summary))
        else:
            stamped.append(SimpleNamespace(**{**vars(candidate), "query_summary": summary}))
    return stamped


_NOW = datetime(2026, 9, 30, tzinfo=UTC)
_ACT = "The Chordettes"
_LOLLIPOP = "Lollipop"
# The Full Auto context of #581: the Stand by Me soundtrack.
_SOUNDTRACK_CONTEXT = {
    "current_album": "Stand By Me: Original Motion Picture Soundtrack",
    "current_album_artist": "Various Artists",
    "current_date": "1986",
}


# ---- synthetic catalog --------------------------------------------------------------------------


def _release(
    release_id: str,
    title: str,
    date: str | None,
    artist: str = _ACT,
    *secondary: str,
    primary: str = "Album",
    group: str | None = None,
    group_date: str | None = None,
    country: str | None = "US",
    status: str | None = "Official",
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id, title, date, country, status, group or f"group-{release_id}", title,
        group_date or date, secondary, primary, artist,
    )  # fmt: skip


def _recording(
    recording_id: str,
    title: str,
    *releases: MusicBrainzRelease,
    artist: str = _ACT,
    length_ms: int = 130_000,
) -> MusicBrainzRecording:
    return MusicBrainzRecording(recording_id, title, artist, length_ms, releases, _NOW, False)


# "The Little Adventures of The Chordettes": its group's only release, dated 1950-03-10.
_LITTLE_ADVENTURES = _release(
    "dd571e55", "The Little Adventures of The Chordettes", "1950-03-10", group="7940ee80",
    country=None,
)  # fmt: skip
_LOLLIPOP_RECORDING = _recording(
    "3184f88b",
    _LOLLIPOP,
    _LITTLE_ADVENTURES,
    # MusicBrainz also dates two collections before the single (placeholder dates).
    _release("8d77a1c7", "Greatest Hits", "1954-01-01", status=None),
    _release("7bd1d185", "The Chordettes' Best", "1957-01-01", "Compilation"),
    _release("24a4e12c", _LOLLIPOP, "1958", primary="Single", group="53580c94",
             group_date="1958-02"),
    _release("1f2b73de", "Lollipop / Baby Come-A Back-A", "1958-02", primary="Single",
             group="53580c94"),
    _release("f0b78df3", "Never on Sunday", "1959", group="9304d374", country="IT"),
    _release("96f216e1", "Stand by Me: Original Motion Picture Soundtrack", "1986",
             "Various Artists", "Compilation", "Soundtrack", group="145ac56d",
             group_date="1986-08-08"),
)  # fmt: skip


class _Catalog:
    """MusicBrainz stand-in: every search returns every recording (search order kept)."""

    def __init__(self, *recordings: MusicBrainzRecording) -> None:
        self._recordings = {recording.recording_id: recording for recording in recordings}
        self.lookups: list[str] = []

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
                original_album_hint=True,
            )
            for item in self._recordings.values()
        )

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        self.lookups.append(recording_id)
        return self._recordings[recording_id]

    def release_group_editions(self, _group_id: str, **_kwargs: object) -> tuple[Any, ...]:
        return ()


def _database(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _research(
    tmp_path: Path,
    catalog: _Catalog,
    *,
    title: str,
    artist: str = _ACT,
    album: str = "Stand By Me: Original Motion Picture Soundtrack",
    album_artist: str = "Various Artists",
    seconds: float = 131.6,
) -> list[CandidateRecord]:
    path = tmp_path / f"{artist} - {title}.mp3"
    factory = _database(tmp_path)
    with factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
            album_artist=album_artist, track_number=None, track_total=None, disc_number=None,
            disc_total=None, year=None, date="1986", genre=None, artwork_count=1,
            duration_seconds=seconds, bitrate=192000, sample_rate=44100, channels=2,
        )  # fmt: skip
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=seconds,
            generated_at=_NOW,
        )
        session.commit()
    DeepResearchService(session_factory=factory, musicbrainz=catalog, now=lambda: _NOW).identify(
        path
    )
    with factory() as session:
        return IdentificationReviewRepository(session).list_current_candidates(path, limit=10)


# ---- the guard itself ---------------------------------------------------------------------------


def test_the_chordettes_1950_collection_predates_lollipops_single() -> None:
    assert (ALBUM_BEFORE_SINGLE_YEARS, ALBUM_BEFORE_SINGLE_MAXIMUM_YEARS) == (4, 12)
    predating = research._albums_predating_own_single(_LOLLIPOP_RECORDING)
    assert predating == frozenset({"dd571e55"})
    # It is no longer the recording's first release (the 1954 collection is).
    assert research._recording_first_year(_LOLLIPOP_RECORDING) == 1954


@pytest.mark.parametrize(
    ("single", "marked"),
    [
        # "Mr. Sandman", a 1954 single: four years, the smallest production gap.
        ("1954", True),
        ("1953", False),  # three years: an album's later single
        ("1951", False),
        ("1962", True),  # twelve years
        ("1963", False),  # thirteen: a reissue of an old hit proves nothing
    ],
)
def test_the_single_must_come_four_to_twelve_years_after_the_album(
    single: str, marked: bool
) -> None:
    recording = _recording(
        "mr-sandman", "Mr. Sandman", _LITTLE_ADVENTURES,
        _release("sandman-single", "Mr. Sandman / I Don't Want to See You Cryin'", single,
                 primary="Single"),
    )  # fmt: skip
    assert (research._albums_predating_own_single(recording) == {"dd571e55"}) is marked


def test_an_album_track_released_as_a_single_years_later_keeps_its_album() -> None:
    """Jeff Buckley's "Hallelujah": Grace (1994), a single in 2007. Grace's other editions carry
    the recording, so nothing contradicts the album's date."""

    buckley = "Jeff Buckley"
    recording = _recording(
        "hallelujah", "Hallelujah",
        _release("grace-us", "Grace", "1994-08-23", buckley, group="grace"),
        _release("grace-eu", "Grace", "1994-08-23", buckley, group="grace", country="XE"),
        _release("grace-legacy", "Grace", "2004-08-24", buckley, group="grace"),
        _release("hallelujah-2007", "Hallelujah", "2007", buckley, primary="Single"),
        artist=buckley,
    )  # fmt: skip
    assert research._albums_predating_own_single(recording) == frozenset()


def test_an_earlier_release_of_the_recording_corroborates_the_album() -> None:
    """A later album that is its group's only release on the recording is not judged while an
    earlier release carries the recording (Bill Anderson's "Still", 1963, before "From This Pen",
    1965)."""

    anderson = "Bill Anderson"
    recording = _recording(
        "still", "Still",
        _release("still-1963", "Still", "1963", anderson),
        _release("from-this-pen", "From This Pen", "1965", anderson),
        _release("still-single", "Still", "1970", anderson, primary="Single"),
        artist=anderson,
    )  # fmt: skip
    assert research._albums_predating_own_single(recording) == frozenset({"still-1963"})
    # Without the 1963 album the 1965 one would be judged.
    alone = _recording("still", "Still", *recording.releases[1:], artist=anderson)
    assert research._albums_predating_own_single(alone) == frozenset({"from-this-pen"})


@pytest.mark.parametrize(
    ("artist", "title", "album", "album_date", "single"),
    [
        ("Lorraine Ellison", "Stay With Me", "Heart & Soul", "1966", "1989"),
        ("Cream", "White Room", "Wheels of Fire: In the Studio", "1968", "1989"),
        ("The Doobie Brothers", "Listen to the Music", "Toulouse Street", "1972-07", "1989"),
        ("Bill Anderson", "Still", "Still", "1963", "1983"),
    ],
)
def test_a_reissued_old_hit_says_nothing_about_the_albums_date(
    artist: str, title: str, album: str, album_date: str, single: str
) -> None:
    """The production cache's only act albums a 13+ year gap would mark: the album is the song's
    own, its original single sits on another MusicBrainz recording, and this recording's single is
    a reissue decades later."""

    recording = _recording(
        "reissued", title,
        _release("album", album, album_date, artist),
        _release("reissue-single", title, single, artist, primary="Single"),
        artist=artist,
    )  # fmt: skip
    assert research._albums_predating_own_single(recording) == frozenset()


def test_a_later_edition_of_an_older_album_is_judged_by_its_own_date() -> None:
    """A 2023 edition of a 1991 album carries the recording, with a 2023 single: the edition is
    not dated before the single (whether the song belongs to the 1991 album is the later-edition
    rules' question)."""

    parker = "Christian Parker"
    recording = _recording(
        "innocent-eyes", "Innocent Eyes",
        _release("wonderland-2023", "Wonderland", "2023-05-05", parker, group="wonderland",
                 group_date="1991-11"),
        _release("innocent-2023", "Innocent Eyes", "2023-04-07", parker, primary="Single"),
        artist=parker,
    )  # fmt: skip
    assert research._albums_predating_own_single(recording) == frozenset()


def test_without_the_acts_own_single_nothing_is_judged() -> None:
    recording = _recording(
        "no-single", "Album Song",
        _release("album-1950", "Old Album", "1950"),
        _release("va-1990", "Hits of the Fifties", "1990", "Various Artists", "Compilation"),
        _release("single-other", "Another Song", "1958", primary="Single"),
    )  # fmt: skip
    assert research._albums_predating_own_single(recording) == frozenset()


def test_an_undated_lone_release_takes_its_groups_first_date() -> None:
    """Frank Sinatra "Strangers in the Night" (1966 single) linked to one undated release of
    "Songs for Swingin' Lovers!" (group first release 1956-03-05)."""

    sinatra = "Frank Sinatra"
    recording = _recording(
        "strangers", "Strangers in the Night",
        _release("swingin", "Songs for Swingin\N{RIGHT SINGLE QUOTATION MARK} Lovers", None,
                 sinatra, group="swingin", group_date="1956-03-05", country=None),
        _release("strangers-single", "Strangers in the Night / Oh, You Crazy Moon", "1966",
                 sinatra, primary="Single"),
        _release("strangers-lp", "Strangers in the Night", "1966", sinatra),
        artist=sinatra,
    )  # fmt: skip
    assert research._albums_predating_own_single(recording) == frozenset({"swingin"})


# ---- research: the marker, the ranking, and the reverse chronology ------------------------------


def test_research_marks_the_collection_and_proposes_the_songs_album_first(tmp_path: Path) -> None:
    catalog = _Catalog(_LOLLIPOP_RECORDING)

    candidates = _research(tmp_path, catalog, title=_LOLLIPOP)

    albums = [item.album for item in candidates]
    assert albums[:2] == ["Never on Sunday", "The Little Adventures of The Chordettes"]
    never_on_sunday, little_adventures = candidates[:2]
    assert ALBUM_PREDATES_SINGLE_MARKER in little_adventures.query_summary
    assert little_adventures.confidence_score < never_on_sunday.confidence_score
    assert not _full_auto_candidate_has_canonical_original_release(
        little_adventures, **_SOUNDTRACK_CONTEXT
    )
    # The 1950 date no longer makes "Never on Sunday" (1959) materially later than the song, nor
    # the collection its earlier album.
    assert ALBUM_PREDATES_SINGLE_MARKER not in never_on_sunday.query_summary
    assert MATERIALLY_LATER_ALBUM_MARKER not in never_on_sunday.query_summary
    assert EARLIER_ALBUM_SAME_SONG_MARKER not in never_on_sunday.query_summary
    assert all(ALBUM_BEFORE_SINGLE_POLICY_MARKER in item.query_summary for item in candidates)
    assert not any(album_before_single_may_change(item) for item in candidates)
    assert catalog.lookups == ["3184f88b"]  # no request added


def test_a_genuine_album_before_a_later_single_is_unchanged(tmp_path: Path) -> None:
    buckley = "Jeff Buckley"
    recording = _recording(
        "hallelujah", "Hallelujah",
        _release("grace-us", "Grace", "1994-08-23", buckley, group="grace"),
        _release("grace-eu", "Grace", "1994-08-23", buckley, group="grace", country="XE"),
        _release("hallelujah-2007", "Hallelujah", "2007", buckley, primary="Single"),
        artist=buckley,
        length_ms=413_000,
    )  # fmt: skip

    candidates = _research(
        tmp_path,
        _Catalog(recording),
        title="Hallelujah",
        artist="Jeff Buckley",
        album="Grace",
        album_artist="Jeff Buckley",
        seconds=413.0,
    )

    assert candidates[0].album == "Grace"
    assert ALBUM_PREDATES_SINGLE_MARKER not in candidates[0].query_summary


# ---- Full Auto: no route writes the marked album ------------------------------------------------


_FRESH = (
    f"Deep Research used canonical recording data and original-release chronology "
    f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release context; "
    f"{ALBUM_PREDATES_SINGLE_MARKER}. Human review remains required. "
    f"{PRECISION_GUARDS_POLICY_MARKER}. {ALBUM_BEFORE_SINGLE_POLICY_MARKER}."
)


def _candidate(summary: str = _FRESH, **changes: object) -> Any:
    values: dict[str, object] = {
        "id": "candidate",
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": "3184f88b",
        "provider_release_id": "dd571e55",
        "release_group_id": "7940ee80",
        "title": _LOLLIPOP,
        "artist": _ACT,
        "album": "The Little Adventures of The Chordettes",
        "release_date": "1950-03-10",
        "original_release_date": "1950",
        "edition": "Official",
        "confidence_score": 0.97,
        "recording_confidence_score": 0.97,
        "release_confidence_score": 0.49,
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def test_full_auto_refuses_every_album_route_for_the_marked_album() -> None:
    unmarked = _candidate(_FRESH.replace(f"; {ALBUM_PREDATES_SINGLE_MARKER}", ""))
    assert _full_auto_candidate_has_canonical_original_release(unmarked, **_SOUNDTRACK_CONTEXT)

    marked = _candidate()
    assert not _full_auto_candidate_has_canonical_original_release(marked, **_SOUNDTRACK_CONTEXT)
    evidence = [
        SimpleNamespace(
            kind="original_album_web_search", supports=True, source="Discogs", summary=""
        )
    ]
    assert not _catalog_album_evidence_is_sufficient(
        marked,  # type: ignore[arg-type]
        evidence,
        current_artist=_ACT,
        current_album="The Little Adventures of The Chordettes",
        local_seconds=131.6,
    )
    # The file's own album keeps its date too.
    assert (
        _full_auto_same_album_original_date(
            marked,  # type: ignore[arg-type]
            current_album="The Little Adventures of The Chordettes",
            current_album_artist=_ACT,
            current_date="2012",
        )
        is None
    )


# ---- resolver 24: only what the guard can change is researched again ----------------------------

_SAVED = (
    f"Deep Research ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release "
    f"context. Human review remains required. {PRECISION_GUARDS_POLICY_MARKER}. "
    f"{LATER_ALBUM_GUARDS_POLICY_MARKER}. {EARLIER_ALBUM_GUARDS_POLICY_MARKER}. "
    f"{STANDARD_EDITION_BONUS_POLICY_MARKER}."
)


def _saved(album: str, date: str, summary: str = _SAVED, **changes: object) -> Any:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": album,
        "title": _LOLLIPOP,
        "artist": _ACT,
        "original_release_date": date,
        "release_date": date,
        "query_summary": summary,
        "release_disc_number": 1,
        "status": "proposed",
        "confidence_score": 0.97,
        "recording_confidence_score": 0.97,
        "release_confidence_score": 0.49,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def _with(summary: str, marker: str) -> str:
    return summary.replace(". Human review", f"; {marker}. Human review", 1)


def test_resolver_24_repeats_only_research_the_guard_can_change() -> None:
    # 0.7.26 bumped the resolver to 25, whose hits-collection rule also researches a pre-LP-era
    # album once more (test_v0726_hits_collection.py).
    # 0.7.31 bumped it to 26 (test_v0731_same_year_albums.py).
    # 0.7.32 bumped it to 27 (test_v0732_official_first_release.py).
    # 0.7.33 bumped it to 28 (test_v0733_tagged_live_album.py).
    # 0.7.73 bumped it to 29 (test_v0773_album_choice_rules.py).
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    changed = [
        _saved("The Little Adventures of The Chordettes", "1950"),
        _saved("Pain in My Heart", "1964"),
        # An earlier-album or materially-later hold the 1950 date may have caused.
        _saved("Never on Sunday", "1959", _with(_SAVED, MATERIALLY_LATER_ALBUM_MARKER)),
        _saved("Later Album", "1971", _with(_SAVED, EARLIER_ALBUM_SAME_SONG_MARKER)),
    ]
    unchanged = [
        _saved("Rumours", "1977"),
        _saved(
            "Old LP",
            "1958",
            f"{_SAVED} {ALBUM_BEFORE_SINGLE_POLICY_MARKER}. {HITS_COLLECTION_POLICY_MARKER}.",
        ),
        _saved(_LOLLIPOP, "1958", _with(_SAVED, ORIGINAL_SINGLE_MARKER)),
        _saved("The Film", "1955", _with(_SAVED, VA_ORIGINAL_MARKER)),
        _saved("Old LP", "1958", provider="acoustid+musicbrainz"),
    ]
    for candidate in changed:
        assert album_before_single_may_change(candidate), candidate.album
        assert settled_deep_research_resolver_versions(240.0, 239.2, [candidate]) == (
            (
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
                "31-accuracy-engine",
                "30-release-rules",
                "29-album-choice-rules",
                "28-tagged-live-album",
                "27-official-first-release",
                "26-same-year-albums",
                "25-hits-collection",
                "24-album-before-single",
            )
            if candidate.album == "Later Album"
            else (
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
                "31-accuracy-engine",
                "30-release-rules",
                "29-album-choice-rules",
                "28-tagged-live-album",
                "27-official-first-release",
                "26-same-year-albums",
                "25-hits-collection",
            )  # pre-LP era: resolver 25 researches it too
        )
    for candidate in unchanged:
        assert not album_before_single_may_change(candidate), candidate.album
    assert settled_deep_research_resolver_versions(240.0, 239.2, _album_choice_ran(unchanged)) == (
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
        "31-accuracy-engine",
        "30-release-rules",
        "29-album-choice-rules",
        "28-tagged-live-album",
        "27-official-first-release",
        "26-same-year-albums",
        "25-hits-collection",
        "24-album-before-single",
        "23-standard-edition-bonus",
        "22-earlier-album-same-song",
        "21-later-album-guards",
        "20-decoded-duration",
        "19-duration-priority",
    )


def _library(
    monkeypatch: pytest.MonkeyPatch, candidate: object, decision: object | None = None
) -> LibraryProcessingService:
    class Review:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            return (candidate,)

        def get_latest_decision(self, _path: Path) -> object | None:
            return decision

    class Work:
        def __init__(self, _session: object) -> None:
            pass

        def current_run_is_settled_research(
            self, _record_id: int, *, resolver_version: str, scoring_policy_version: str
        ) -> bool:
            return resolver_version == "23-standard-edition-bonus"

    monkeypatch.setattr(processing, "IdentificationReviewRepository", Review)
    monkeypatch.setattr(processing, "IdentificationWorkRepository", Work)
    monkeypatch.setattr(processing, "_candidate_has_unreviewed_metadata_changes", lambda *_: False)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_policy_version="deep-v12-earliest_album-primary_only-feat",
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda _record: True)
    return service


def _record(tmp_path: Path) -> Any:
    return SimpleNamespace(
        id=1,
        path=tmp_path / "06 Lollipop.mp3",
        candidate_count=1,
        identification_state=IdentificationState.IDENTIFIED,
        review_state=ReviewState.REQUIRED,
        confidence_score=0.97,
        album="Stand By Me: Original Motion Picture Soundtrack",
        album_artist="Various Artists",
        artist=_ACT,
        title=_LOLLIPOP,
        duration_seconds=131.6,
        fingerprint_duration_seconds=131.6,
    )


def test_library_processing_researches_a_changed_proposal_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = _record(tmp_path)
    saved = _saved("The Little Adventures of The Chordettes", "1950")

    service = _library(monkeypatch, saved)
    assert service._research_is_settled(record) is False
    assert service._needs_deep_research(record) is True

    stamped = _saved(
        "The Little Adventures of The Chordettes",
        "1950",
        f"{_with(_SAVED, ALBUM_PREDATES_SINGLE_MARKER)} {ALBUM_BEFORE_SINGLE_POLICY_MARKER}."
        # 0.7.26: a pre-LP-era album also needs the hits-collection stamp.
        f" {HITS_COLLECTION_POLICY_MARKER}.",
    )
    settled = _library(monkeypatch, stamped)
    assert settled._research_is_settled(record) is True  # resolver 23 still settles it
    assert settled._needs_deep_research(record) is False

    # A reviewer's decision stays authoritative.
    manual = _library(
        monkeypatch, saved, decision=SimpleNamespace(origin="manual", decision="approved")
    )
    assert manual._needs_deep_research(record) is False


def test_a_copys_pre_lp_proposal_needs_the_album_before_single_stamp_to_be_reused() -> None:
    inventory = SimpleNamespace(
        path=Path("The Chordettes - Lollipop.mp3"),
        title=_LOLLIPOP,
        artist=_ACT,
        album="Time Life: The Fabulous Fifties Collection",
        album_artist="Various Artists",
    )

    def copy(summary: str) -> Any:
        return SimpleNamespace(
            provider="musicbrainz-deep-research",
            provider_recording_id="3184f88b",
            provider_release_id="f0b78df3",
            release_group_id="9304d374",
            title=_LOLLIPOP,
            artist=_ACT,
            album="Never on Sunday",
            confidence_score=0.97,
            recording_confidence_score=0.97,
            release_confidence_score=0.49,
            query_summary=summary,
            edition="IT · Official",
            release_date="1959",
            original_release_date="1959",
            source_url=None,
            rank=1,
            retrieved_at=_NOW,
            genre=None,
            composer=None,
            producer=None,
            publisher=None,
        )

    old = copy(_SAVED)
    assert not research._retained_fingerprint_proposals(inventory, [old], scope="audio_cohort")
    # 0.7.26: a pre-LP-era album also needs the hits-collection stamp
    # (test_v0726_hits_collection.py).
    stamps = f"{ALBUM_BEFORE_SINGLE_POLICY_MARKER}. {HITS_COLLECTION_POLICY_MARKER}."
    assert not research._retained_fingerprint_proposals(
        inventory, [copy(f"{_SAVED} {ALBUM_BEFORE_SINGLE_POLICY_MARKER}.")], scope="audio_cohort"
    )
    stamped = copy(f"{_SAVED} {stamps}")
    ((_score, _rank, kept),) = research._retained_fingerprint_proposals(
        inventory, [stamped], scope="audio_cohort"
    )
    assert kept.query_summary.endswith(
        f" {stamps} {SAME_YEAR_ALBUM_POLICY_MARKER}. {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."
        f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
    )
    # A carried marker holds the reused album too.
    marked = copy(f"{_with(_SAVED, ALBUM_PREDATES_SINGLE_MARKER)} {stamps}")
    ((_score, _rank, carried),) = research._retained_fingerprint_proposals(
        inventory, [marked], scope="audio_cohort"
    )
    assert ALBUM_PREDATES_SINGLE_MARKER in carried.query_summary
    assert not _full_auto_candidate_has_canonical_original_release(carried, **_SOUNDTRACK_CONTEXT)
