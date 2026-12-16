"""0.7.79 part B: Deep Research with the Discogs release proof and the credit model (resolver 32).

End to end on temporary databases with stand-ins for MusicBrainz and Discogs: Patti Page's 1950
"Tennessee Waltz" (MusicBrainz knows only a 1995 compilation; the recorded Discogs answers prove
the 1950 single), a composer-credited Disney file ("Frank Churchill - Dumbo: Baby Mine", whose
fingerprint names Betty Noyes' recording) and a classical recording credited to Johann Strauss II
(the fingerprint names an orchestra). No provider is contacted.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.credit_model import (
    CLASSICAL_CREDIT_MARKER,
    COMPOSER_AS_PERFORMER_MARKER,
    COMPOSER_CREDIT_MARKER,
    ComposerCue,
    CreditModelPolicy,
    RecordingCredit,
    artist_tag_composer_cue,
    classical_composer,
    credited_song_title,
    names_song,
    performer_from_recordings,
    written_artist,
    written_composer,
)
from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    evidence_rules_may_change,
    settled_deep_research_resolver_versions,
)
from beatneat.application.discogs_proof import (
    DISCOGS_PROOF_PROVIDER,
    DiscogsProofPolicy,
)
from beatneat.application.release_policy import AlbumChoicePolicy
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateRecord
from beatneat.providers.catalog_search import _match_from_cache
from beatneat.providers.discogs_release import DiscogsMasterFacts, DiscogsTrack
from beatneat.providers.musicbrainz import (
    MusicBrainzArtistIdentity,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)

_NOW = datetime(2026, 10, 19, 12, tzinfo=UTC)
_FIXTURE = json.loads(
    (Path(__file__).parent / "data" / "discogs_release_proof_20261019.json").read_text(
        encoding="utf-8"
    )
)
_counter = [0]
# U+2236 RATIO and U+2019 RIGHT SINGLE QUOTATION MARK, as the library's tags write them.
_RATIO = chr(0x2236)
_APOSTROPHE = chr(0x2019)


def _release(
    title: str, date: str | None, *secondary: str, credit: str, primary: str = "Album"
) -> MusicBrainzRelease:
    _counter[0] += 1
    return MusicBrainzRelease(
        f"00000000-0000-4000-8779-{_counter[0]:012d}",
        title,
        date,
        "US",
        "Official",
        f"group-{title}",
        title,
        date,
        secondary,
        primary,
        credit,
    )


def _recording(
    number: int, title: str, artist: str, seconds: int, *releases: MusicBrainzRelease
) -> MusicBrainzRecording:
    return MusicBrainzRecording(
        f"11111111-0000-4000-8779-{number:012d}",
        title,
        artist,
        seconds * 1000,
        releases,
        _NOW,
        False,
        artist_identities=(
            MusicBrainzArtistIdentity(f"22222222-0000-4000-8779-{number:012d}", artist, artist),
        ),
    )


class _MusicBrainz:
    """Search returns the ``searchable`` recordings; every recording can be opened."""

    def __init__(self, *recordings: MusicBrainzRecording, searchable: int | None = None) -> None:
        self.recordings = {item.recording_id: item for item in recordings}
        self.searchable = list(recordings)[: len(recordings) if searchable is None else searchable]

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
            )
            for item in self.searchable
        )

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        return self.recordings[recording_id]

    def cached_recording(self, recording_id: str) -> MusicBrainzRecording | None:
        return self.recordings.get(recording_id)

    def release_group_editions(self, _group: str, **_kwargs: object) -> tuple[Any, ...]:
        return ()

    def artist_singles(self, *_args: object, **_kwargs: object) -> tuple[Any, ...]:
        return ()


class _DiscogsCatalog:
    """The Discogs catalog search's recorded answers for one song."""

    def __init__(self, name: str | None) -> None:
        self.name = name

    def search_original_albums(self, **_kwargs: object) -> tuple[Any, ...]:
        if self.name is None:
            return ()
        entry = _FIXTURE["master_searches"][self.name]
        retrieved = datetime.fromisoformat(entry["retrieved_at"]).replace(tzinfo=UTC)
        return tuple(_match_from_cache(row, retrieved) for row in entry["matches"])


class _DiscogsRelease:
    """Discogs master facts: the recorded 0.7.11 tracklists, nothing fetched."""

    def __init__(self) -> None:
        self.fetches: list[int] = []

    def master(self, master_id: int, *, fetch: bool = True, **_kwargs: object) -> Any:
        if fetch:
            self.fetches.append(master_id)
            return None
        tracks = _FIXTURE["master_tracklists"].get(str(master_id))
        if tracks is None:
            return None
        return DiscogsMasterFacts(
            master_id, None, (), None, None, tuple(DiscogsTrack(*t) for t in tracks),
            None, None, _NOW, True, complete=False,
        )  # fmt: skip

    def release(self, _release_id: int, *, fetch: bool = True, **_kwargs: object) -> Any:
        return None


def _database(folder: Path) -> SessionFactory:
    return create_session_factory(create_database(folder / "inventory.sqlite3"))


def _seed(
    factory: SessionFactory,
    path: Path,
    *,
    title: str,
    artist: str,
    album: str,
    seconds: float,
    composer: str | None = None,
    fingerprint_matches: tuple[tuple[float, tuple[str, ...]], ...] = (),
) -> None:
    with factory() as session:
        repository = InventoryRepository(session)
        record = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
            album_artist="Various Artists", track_number=1, track_total=20, disc_number=None,
            disc_total=None, year=None, date="1995", genre=None, artwork_count=1,
            duration_seconds=seconds, bitrate=192000, sample_rate=44100, channels=2,
            composer=composer,
        )  # fmt: skip
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=record.id,
            fingerprint_payload="fingerprint",
            duration_seconds=seconds,
            generated_at=_NOW,
        )
        if fingerprint_matches:
            run = work.begin_identification_run(
                inventory_record_id=record.id,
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
            for index, (score, recordings) in enumerate(fingerprint_matches):
                work.store_provider_result(
                    identification_run_id=run.id,
                    provider_lookup_job_id=job.id,
                    provider="acoustid",
                    result_kind="fingerprint_match",
                    external_id=f"acoustid-{index}",
                    payload={"score": score, "recording_ids": list(recordings)},
                    from_cache=False,
                    retrieved_at=_NOW,
                )
            work.finish_provider_lookup(
                job.id, attempt_id=job.attempt_id, status="succeeded", now=_NOW
            )
            work.finish_identification_run(
                run.id, status="completed", final_disposition="unresolved", summary="x", now=_NOW
            )
        session.commit()


def _research(
    tmp_path: Path,
    musicbrainz: _MusicBrainz,
    *,
    title: str,
    artist: str,
    album: str = "Golden Years",
    seconds: float = 181.0,
    composer: str | None = None,
    discogs: str | None = None,
    fingerprint_matches: tuple[tuple[float, tuple[str, ...]], ...] = (),
    **policies: Any,
) -> tuple[list[CandidateRecord], _DiscogsRelease]:
    path = tmp_path / f"{title}.mp3"
    factory = _database(tmp_path)
    _seed(
        factory, path, title=title, artist=artist, album=album, seconds=seconds,
        composer=composer, fingerprint_matches=fingerprint_matches,
    )  # fmt: skip
    release = _DiscogsRelease()
    DeepResearchService(
        session_factory=factory,
        musicbrainz=musicbrainz,  # type: ignore[arg-type]
        original_album_web=None,
        discogs_catalog=_DiscogsCatalog(discogs),  # type: ignore[arg-type]
        now=lambda: _NOW,
        discogs_release=release,  # type: ignore[arg-type]
        **policies,
    ).identify(path)
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    return sorted(candidates, key=lambda item: item.rank), release


# ---- the Discogs release proof -------------------------------------------------------------------

_GREATEST = _recording(
    1,
    "Tennessee Waltz",
    "Patti Page",
    181,
    _release("Greatest Songs", "1995", "Compilation", credit="Patti Page"),
)


def test_discogs_proves_the_1950_single_musicbrainz_lacks(tmp_path: Path) -> None:
    candidates, release = _research(
        tmp_path,
        _MusicBrainz(_GREATEST),
        title="Tennessee Waltz",
        artist="Patti Page",
        discogs="patti_page_tennessee_waltz",
    )

    lead = candidates[0]
    assert lead.provider == DISCOGS_PROOF_PROVIDER
    assert (lead.album, lead.original_release_date, lead.album_artist) == (
        "The Tennessee Waltz / Long Long Ago",
        "1950",
        "Patti Page",
    )
    assert "Human Review is mandatory" in lead.query_summary
    assert any(item.provider != DISCOGS_PROOF_PROVIDER for item in candidates)
    # The default request budget asked for the earliest single's master.
    assert release.fetches


def test_a_settings_choice_turns_the_proposals_off(tmp_path: Path) -> None:
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(_GREATEST),
        title="Tennessee Waltz",
        artist="Patti Page",
        discogs="patti_page_tennessee_waltz",
        discogs_proof_policy=DiscogsProofPolicy(mode="corroborate_only"),
    )
    assert all(item.provider != DISCOGS_PROOF_PROVIDER for item in candidates)


def test_musicbrainz_as_early_keeps_its_own_release(tmp_path: Path) -> None:
    original = _recording(
        2,
        "Tennessee Waltz",
        "Patti Page",
        181,
        _release("Patti Page Sings", "1950", credit="Patti Page"),
    )
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(original),
        title="Tennessee Waltz",
        artist="Patti Page",
        discogs="patti_page_tennessee_waltz",
    )
    assert candidates, "research proposed nothing"
    assert candidates[0].provider != DISCOGS_PROOF_PROVIDER, [
        (item.provider, item.album, item.original_release_date) for item in candidates
    ]


def test_resolver_32_researches_a_run_discogs_can_now_prove() -> None:
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    record = SimpleNamespace(artist="Patti Page", composer=None, album="Golden Years")
    saved = (
        SimpleNamespace(
            provider="musicbrainz-deep-research",
            rank=1,
            album="Greatest Songs",
            title="Tennessee Waltz",
            artist="Patti Page",
            original_release_date="1995",
            release_date="1995",
            release_group_id="g",
            query_summary="Deep Research used tags. release-rules policy v1.",
        ),
    )

    def answers() -> tuple[tuple[str | None, str | None], ...]:
        return (("1950", "Patti Page"),)

    assert evidence_rules_may_change(saved, record, answers)
    assert settled_deep_research_resolver_versions(None, None, saved, record, answers) == (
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
    # Without a pre-1965 Discogs master of the act, resolver 31's run stays settled.
    later = settled_deep_research_resolver_versions(
        None, None, saved, record, lambda: (("1995", "Patti Page"),)
    )
    assert later[:13] == (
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
    )


# ---- the credit model ---------------------------------------------------------------------------

_NOYES = _recording(
    10,
    "Baby Mine",
    "Betty Noyes",
    128,
    _release("Dumbo", "1941", "Soundtrack", credit="Various Artists"),
)
_COMPOSER_SONGBOOK = _recording(
    11,
    "Baby Mine",
    "Frank Churchill",
    150,
    _release("Frank Churchill Songbook", "1990", credit="Frank Churchill"),
)


def test_a_composer_credited_file_takes_the_performer_its_fingerprint_names(
    tmp_path: Path,
) -> None:
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(_COMPOSER_SONGBOOK, _NOYES, searchable=1),
        title=f"Dumbo{_RATIO} Baby Mine",
        artist="Frank Churchill",
        composer="Frank Churchill/Ned Washington",
        seconds=128.0,
        fingerprint_matches=((0.97, (_NOYES.recording_id,)),),
    )

    performer = next(item for item in candidates if item.artist == "Betty Noyes")
    assert COMPOSER_CREDIT_MARKER in performer.query_summary
    assert performer.composer == "Frank Churchill/Ned Washington"
    assert "Human Review is mandatory" in performer.query_summary
    # The composer's own songbook recording, which the fingerprint does not name, is no answer.
    assert all(item.artist != "Frank Churchill" for item in candidates)


def test_the_credit_model_can_be_turned_off(tmp_path: Path) -> None:
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(_COMPOSER_SONGBOOK, _NOYES, searchable=1),
        title=f"Dumbo{_RATIO} Baby Mine",
        artist="Frank Churchill",
        composer="Frank Churchill/Ned Washington",
        seconds=128.0,
        fingerprint_matches=((0.97, (_NOYES.recording_id,)),),
        credit_model_policy=CreditModelPolicy(mode="off"),
    )
    assert all(COMPOSER_CREDIT_MARKER not in item.query_summary for item in candidates)
    assert all(item.artist != "Betty Noyes" for item in candidates)


_REDEL = _recording(
    20,
    "Roses From the South, op. 388, waltz",
    "Orchestre symphonique de Radio Télé Luxembourg, Kurt Redel",
    479,
    _release("Nights in Vienna", "1995", "Compilation", credit="Various Artists"),
)


@pytest.mark.parametrize(
    ("convention", "expected"),
    [
        ("performer", "Orchestre symphonique de Radio Télé Luxembourg, Kurt Redel"),
        ("composer", "Johann Strauss II"),
        (
            "composer_performer",
            "Johann Strauss II; Orchestre symphonique de Radio Télé Luxembourg, Kurt Redel",
        ),
    ],
)
def test_the_classical_artist_convention(tmp_path: Path, convention: str, expected: str) -> None:
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(_REDEL, searchable=0),
        title="Roses From The South, Op. 388, Waltz",
        artist="Johann Strauss II",
        composer="Johann Strauss II",
        seconds=479.0,
        fingerprint_matches=((0.99, (_REDEL.recording_id,)),),
        credit_model_policy=CreditModelPolicy(classical_artist=convention),  # type: ignore[arg-type]
    )
    credited = [item for item in candidates if COMPOSER_CREDIT_MARKER in item.query_summary]
    assert credited and credited[0].artist == expected
    assert CLASSICAL_CREDIT_MARKER in credited[0].query_summary


def test_a_classical_composer_credited_as_the_performer_waits_for_review(tmp_path: Path) -> None:
    composer_credited = _recording(
        30,
        "Wine, Woman and Song",
        "Johann Strauss II",
        375,
        _release("Strauss", "1990", credit="Johann Strauss II"),
    )
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(composer_credited),
        title="Wine, Woman And Song",
        artist="Johann Strauss",
        composer="Johann Strauss II",
        seconds=375.0,
    )
    assert candidates and all(
        COMPOSER_AS_PERFORMER_MARKER in item.query_summary for item in candidates
    )


# ---- the credit model's pieces -------------------------------------------------------------------


def test_the_artist_tag_reads_as_the_composer() -> None:
    policy = CreditModelPolicy()

    cue = artist_tag_composer_cue(
        "Mack David, Jerry Livingston & Al Hoffman",
        "Al Hoffman/Jerry Livingston/Mack Davic",
        policy=policy,
    )
    assert cue is not None and cue.kind == "composer_tag"
    assert artist_tag_composer_cue("Waldteufel", None, policy=policy) == ComposerCue(
        "classical", "Waldteufel", True
    )
    assert artist_tag_composer_cue("Patti Page", None, policy=policy) is None
    # A singer-songwriter's own composer tag is a cue; the fingerprint decides (see below).
    assert artist_tag_composer_cue("Paul Simon", "Paul Simon", policy=policy) is not None
    work = artist_tag_composer_cue(
        "Edgar Battle & Eddie Durham",
        None,
        policy=policy,
        work_composers=("Edgar Battle", "Eddie Durham"),
    )
    assert work is not None and work.kind == "work_credit"
    extra = CreditModelPolicy(composer_names=("Leroy Anderson",))
    assert artist_tag_composer_cue("Leroy Anderson", None, policy=extra) is not None
    assert classical_composer("Tchaikovsky") == "Pyotr Ilyich Tchaikovsky"
    assert classical_composer("Antonín Dvořák") == "Antonin Dvorak"


def test_the_songs_own_title() -> None:
    assert credited_song_title(f"Dumbo{_RATIO} Baby Mine") == "Baby Mine"
    assert credited_song_title("I've Got No Strings (Pinocchio, 1940)") == "I've Got No Strings"
    assert names_song(
        f"Ev{_APOSTROPHE}rybody Wants to Be a Cat",
        "Ev'rybody Wants To Be A Cat (The Aristocats, 1970)",
    )


def _credit(
    number: int, artist: str, seconds: int | None, title: str = "Baby Mine"
) -> RecordingCredit:
    return RecordingCredit(f"r{number}", title, artist, None if seconds is None else seconds * 1000)


def test_one_performer_must_stand_out() -> None:
    cue = ComposerCue("composer_tag", "Mack David", False)
    policy = CreditModelPolicy()
    # Ilene Woods at the file's length; another performer 2 s away; a third 50 s away.
    choice = performer_from_recordings(
        (
            _credit(1, "Ilene Woods", 225, "A Dream Is a Wish Your Heart Makes"),
            _credit(2, "Disney Channel Circle of Stars", 228, "A Dream Is a Wish Your Heart Makes"),
            _credit(
                3,
                "Ilene Woods & Cinderella's Mice Chorus",
                275,
                "A Dream Is a Wish Your Heart Makes",
            ),
        ),
        artist="Mack David",
        title="A Dream Is A Wish Your Heart Makes (Cinderella, 1950)",
        local_seconds=225.0,
        cue=cue,
        policy=policy,
    )
    assert choice is not None and choice.performer == "Ilene Woods"
    tied = performer_from_recordings(
        (_credit(1, "Ilene Woods", 225), _credit(2, "Another Singer", 226)),
        artist="Mack David",
        title="Baby Mine",
        local_seconds=225.0,
        cue=cue,
        policy=policy,
    )
    assert tied is None
    # A recording credited to the tagged artist keeps the tag (the composer performs it).
    assert (
        performer_from_recordings(
            (_credit(1, "Mack David", 225), _credit(2, "Ilene Woods", 225)),
            artist="Mack David",
            title="Baby Mine",
            local_seconds=225.0,
            cue=cue,
            policy=policy,
        )
        is None
    )
    # Generic credits name no performer.
    assert (
        performer_from_recordings(
            (_credit(1, "[unknown]", 225),),
            artist="Mack David",
            title="Baby Mine",
            local_seconds=225.0,
            cue=cue,
            policy=policy,
        )
        is None
    )


def test_the_written_artist_and_composer_field() -> None:
    cue = ComposerCue("classical", "Johann Strauss II", True)
    performer = "Vienna Philharmonic, Herbert von Karajan"
    for convention, expected in (
        ("performer", performer),
        ("composer", "Johann Strauss II"),
        ("composer_performer", f"Johann Strauss II; {performer}"),
    ):
        assert (
            written_artist(
                performer,
                cue=cue,
                policy=CreditModelPolicy(classical_artist=convention),  # type: ignore[arg-type]
                featured_artist_policy="primary_only",
                featured_artist_join_style="feat.",
            )
            == expected
        )
    tagged = ComposerCue("composer_tag", "Frank Churchill", False)
    assert written_composer(None, tagged, CreditModelPolicy()) == "Frank Churchill"
    assert written_composer("Ned Washington", tagged, CreditModelPolicy()) == (
        "Ned Washington/Frank Churchill"
    )
    assert written_composer("Frank Churchill/Ned Washington", tagged, CreditModelPolicy()) == (
        "Frank Churchill/Ned Washington"
    )
    assert written_composer(None, tagged, CreditModelPolicy(composer_field="keep_current")) is None


def test_resolver_32_researches_a_composer_credited_run_again() -> None:
    record = SimpleNamespace(artist="John Kander", composer="John Kander", album="Chicago")
    saved = (
        SimpleNamespace(
            provider="musicbrainz-deep-research",
            rank=1,
            album="Chicago",
            title="Class",
            artist="John Kander",
            original_release_date=None,
            release_date=None,
            release_group_id="g",
            query_summary="Deep Research used tags. release-rules policy v1.",
        ),
    )
    assert evidence_rules_may_change(saved, record)
    credited = (
        SimpleNamespace(**{**vars(saved[0]), "query_summary": f"x {COMPOSER_CREDIT_MARKER}."}),
    )
    assert not evidence_rules_may_change(credited, record)


# ---- parts A and B together ----------------------------------------------------------------------


def _record_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the order of part A's accuracy engine and part B's two evidence steps."""

    calls: list[str] = []
    for name, label in (
        ("_with_accuracy_engine", "engine"),
        ("_with_credit_model", "credit_model"),
        ("_with_discogs_release_proof", "discogs_proof"),
    ):
        original = getattr(DeepResearchService, name)

        def wrapper(self: Any, *args: Any, _original: Any = original, _label: str = label,
                    **kwargs: Any) -> Any:  # fmt: skip
            calls.append(_label)
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(DeepResearchService, name, wrapper)
    return calls


def test_research_runs_the_engine_before_the_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record_calls(monkeypatch)
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(_GREATEST),
        title="Tennessee Waltz",
        artist="Patti Page",
        discogs="patti_page_tennessee_waltz",
    )
    # The Discogs proof compares with MusicBrainz's answer after the engine ranked it.
    assert calls == ["engine", "credit_model", "discogs_proof"]
    assert candidates[0].provider == DISCOGS_PROOF_PROVIDER


def test_the_engine_leaves_a_composer_credited_file_to_the_credit_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record_calls(monkeypatch)
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(_COMPOSER_SONGBOOK, _NOYES, searchable=1),
        title=f"Dumbo{_RATIO} Baby Mine",
        artist="Frank Churchill",
        composer="Frank Churchill/Ned Washington",
        seconds=128.0,
        fingerprint_matches=((0.97, (_NOYES.recording_id,)),),
    )
    # The artist tag names the song's composer and the fingerprint names its performer: the
    # credit model, not the engine, decides.
    assert "engine" not in calls
    assert calls == ["credit_model", "discogs_proof"]
    assert any(item.artist == "Betty Noyes" for item in candidates)


def test_a_singer_songwriter_whose_composer_tag_repeats_the_artist_keeps_the_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record_calls(monkeypatch)
    _research(
        tmp_path,
        _MusicBrainz(_GREATEST),
        title="Tennessee Waltz",
        artist="Patti Page",
        composer="Patti Page",
        discogs="patti_page_tennessee_waltz",
    )
    # The artist tag reads as the composer, but the fingerprint names no other performer: the
    # credit model changes nothing, so the engine still checks research's answer.
    assert calls == ["engine", "credit_model", "discogs_proof"]


_REMAKE = _recording(
    3,
    "Tennessee Waltz",
    "Patti Page",
    181,
    _release("Patti Page Today", "1980", credit="Patti Page"),
)


def test_discogs_does_not_prove_a_re_recording_the_fingerprint_names(tmp_path: Path) -> None:
    # The fingerprint names the file's own recording, first released on the act's 1980 album:
    # Discogs' 1950 single is another performance, so it proves nothing for this file (item 22).
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(_REMAKE),
        title="Tennessee Waltz",
        artist="Patti Page",
        discogs="patti_page_tennessee_waltz",
        fingerprint_matches=((0.97, (_REMAKE.recording_id,)),),
    )
    assert candidates, "research proposed nothing"
    assert all(item.provider != DISCOGS_PROOF_PROVIDER for item in candidates)
    assert candidates[0].album == "Patti Page Today"
    # album_choice_version_identity=research_order leaves the Discogs proof as part B built it.
    (tmp_path / "research-order").mkdir()
    order, _release_data = _research(
        tmp_path / "research-order",
        _MusicBrainz(_REMAKE),
        title="Tennessee Waltz",
        artist="Patti Page",
        discogs="patti_page_tennessee_waltz",
        fingerprint_matches=((0.97, (_REMAKE.recording_id,)),),
        album_choice_policy=AlbumChoicePolicy(version_identity="research_order"),
    )
    assert order[0].provider == DISCOGS_PROOF_PROVIDER


def test_discogs_still_proves_a_recording_first_released_on_a_compilation(tmp_path: Path) -> None:
    # The fingerprint's recording is known only from a 1995 compilation: a copy, so the 1950
    # single Discogs proves can be its original.
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(_GREATEST),
        title="Tennessee Waltz",
        artist="Patti Page",
        discogs="patti_page_tennessee_waltz",
        fingerprint_matches=((0.97, (_GREATEST.recording_id,)),),
    )
    assert candidates[0].provider == DISCOGS_PROOF_PROVIDER
    assert candidates[0].original_release_date == "1950"


_DELUXE = _recording(
    20,
    "Undercover",
    "Joey Deluxe",
    200,
    _release("Godzilla: The Album", "1995", "Soundtrack", credit="Various Artists"),
)
_SOLID_STATE = _recording(
    21,
    "Undercover",
    "Solid State",
    200,
    _release("The Dirty Sessions", "2003", credit="Solid State"),
)


@pytest.mark.parametrize("searchable", [0, 1])
def test_a_singer_songwriters_own_recording_keeps_his_credit(
    tmp_path: Path, searchable: int
) -> None:
    # Example: the composer tag names the artist and the fingerprint names his own
    # recording and another act's take (found by the search or only by the fingerprint): he
    # performs the song, so the credit model proposes no other performer and keeps his recording.
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(_DELUXE, _SOLID_STATE, searchable=searchable),
        title="Undercover",
        artist="Joey Deluxe",
        album="Godzilla: The Album",
        composer="Joey Deluxe",
        seconds=200.0,
        fingerprint_matches=((0.98, (_DELUXE.recording_id, _SOLID_STATE.recording_id)),),
    )
    assert candidates, "research proposed nothing"
    assert (candidates[0].artist, candidates[0].album) == ("Joey Deluxe", "Godzilla: The Album")
    assert all(item.artist != "Solid State" for item in candidates)
    assert all(COMPOSER_CREDIT_MARKER not in item.query_summary for item in candidates)
    assert all(COMPOSER_AS_PERFORMER_MARKER not in item.query_summary for item in candidates)


def test_a_composers_recording_of_another_length_is_no_performance_of_the_file(
    tmp_path: Path,
) -> None:
    # The same file, but the artist's own recording is 50 seconds longer: another performance,
    # so the credit model still proposes the performer the fingerprint names.
    longer = _recording(
        22,
        "Undercover",
        "Joey Deluxe",
        250,
        _release("Joey Deluxe Songbook", "2005", credit="Joey Deluxe"),
    )
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(longer, _SOLID_STATE, searchable=1),
        title="Undercover",
        artist="Joey Deluxe",
        album="Godzilla: The Album",
        composer="Joey Deluxe",
        seconds=200.0,
        fingerprint_matches=((0.95, (_SOLID_STATE.recording_id,)),),
    )
    performer = next(item for item in candidates if item.artist == "Solid State")
    assert COMPOSER_CREDIT_MARKER in performer.query_summary


def test_the_tagged_artists_recording_on_another_album_is_no_performance_of_the_file(
    tmp_path: Path,
) -> None:
    # The fingerprint also names a recording credited to the tagged artist at the file's length,
    # but on another album (a score album, a school cast, a later re-recording: Alan Menken,
    # John Kander): that is no proof he performs the file, so the credit model still proposes the
    # performer the fingerprint names.
    songbook = _recording(
        23,
        "Undercover",
        "Joey Deluxe",
        200,
        _release("Joey Deluxe Songbook", "1995", credit="Joey Deluxe"),
    )
    candidates, _release_data = _research(
        tmp_path,
        _MusicBrainz(songbook, _SOLID_STATE, searchable=0),
        title="Undercover",
        artist="Joey Deluxe",
        album="Godzilla: The Album",
        composer="Joey Deluxe",
        seconds=200.0,
        fingerprint_matches=((0.98, (songbook.recording_id, _SOLID_STATE.recording_id)),),
    )
    performer = next(item for item in candidates if item.artist == "Solid State")
    assert COMPOSER_CREDIT_MARKER in performer.query_summary
