"""0.7.39: a written twin Full Auto approved itself must not change the copy's version or date.

Example (v0.7.37): twins written by an earlier Full Auto had moved live
recordings to studio albums, and their byte-identical copies would have followed: John Fogerty
"Centerfield [live]-Copy(1).mp3" (album "Premonition", 1998) to "Centerfield" (1985), Dream
Theater "Acid Rain" from "Live Scenes From New York" to "Train of Thought". Another twin wrote
Pretenders "2000 Miles" to "Learning to Crawl" with 2007, the year of the compilation it came
from. Synthetic UAT fixtures and the real transaction services only; no provider is contacted.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update

from beatneat.application import uat_seed
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.proposal_quality import (
    album_names_source_version,
    qualifier_version_words,
    source_version_words,
    title_qualifier_names_source_version,
)
from beatneat.application.release_policy import LIVE_SOURCE_MARKER, REMIX_SOURCE_MARKER
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.application.written_twin import (
    WrittenTwinValues,
    written_twin_in_history,
    written_value_doubts,
    written_version_changes,
)
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.written_twin_repository import (
    ByteEvent,
    ByteState,
    CandidateFacts,
    DecisionFacts,
    WrittenTwinRepository,
)
from beatneat.domain.identification import WRITTEN_TWIN_PROVIDER


def _values(**changes: Any) -> WrittenTwinValues:
    base: dict[str, Any] = {
        "title": "Centerfield",
        "artist": "John Fogerty",
        "album": "Centerfield",
        "album_artist": "John Fogerty",
        "date": "1985-01-01",
        "genre": None,
        "composer": None,
        "producer": None,
        "publisher": None,
        "track_number": None,
        "track_total": None,
        "disc_number": None,
        "disc_total": None,
    }
    base.update(changes)
    return WrittenTwinValues(**base)


def _release(album: str, original: str | None, *, provider: str = "musicbrainz-deep-research"):  # type: ignore[no-untyped-def]
    return CandidateFacts(
        id="candidate",
        inventory_record_id=3,
        provider=provider,
        provider_recording_id=None,
        provider_release_id=None,
        release_group_id=None,
        album=album,
        edition=None,
        source_url=None,
        scoring_policy_version="deep-v12-earliest_album-primary_only-feat",
        release_date=original,
        original_release_date=original,
    )


# --- the version rules -----------------------------------------------------------------------


def test_the_production_twins_that_moved_live_recordings_are_version_changes() -> None:
    fogerty = written_version_changes(
        _values(),
        title="Centerfield",
        album="Premonition",
        path=Path(r"M:\Music\Main Library\My Music\_Classic Rock")
        / "John Fogerty - Centerfield [live]-Copy(1).mp3",
    )
    assert [change.document() for change in fogerty] == [
        {
            "version": "live",
            "evidence": "file name",
            "value": "John Fogerty - Centerfield [live]-Copy(1).mp3",
        }
    ]
    assert fogerty[0].sentence == (
        'its file name "John Fogerty - Centerfield [live]-Copy(1).mp3" names a live version'
    )
    dream_theater = written_version_changes(
        _values(title="Acid Rain", artist="Dream Theater", album="Train of Thought"),
        title="Acid Rain",
        album="Live Scenes From New York",
        path=Path(r"M:\Music\Main Library\My Music\_Electronica\Dream Theater - Acid Rain.mp3"),
    )
    assert [(change.version, change.evidence, change.value) for change in dream_theater] == [
        ("live", "album", "Live Scenes From New York")
    ]
    radio_edit = written_version_changes(
        _values(title="Soulshine", artist="Gov't Mule", album="Soulshine"),
        title="Soulshine (Radio Edit)",
        album="Soulshine",
        path=Path(r"M:\Music\Gov't Mule - Soulshine-Copy(1).mp3"),
    )
    assert [(change.version, change.evidence) for change in radio_edit] == [("edit", "title")]


def test_research_that_found_a_live_album_is_a_version_change() -> None:
    changes = written_version_changes(
        _values(),
        title="Centerfield",
        album="Premonition",
        path=Path(r"M:\Music\John Fogerty - Centerfield.mp3"),
        research_versions=("live",),
    )
    assert [change.document() for change in changes] == [
        {"version": "live", "evidence": "research", "value": "Premonition"}
    ]
    assert changes[0].sentence == (
        'research of these bytes found the file\'s album "Premonition" to be a live release'
    )


@pytest.mark.parametrize(
    ("title", "album", "written_title", "written_album"),
    [
        # The written album keeps the version.
        ("Centerfield", "Live at the Hall", "Centerfield", "Live at the Hall (Remastered)"),
        ("Acid Rain", "Live Scenes From New York", "Acid Rain", "Score: Live in New York"),
        ("Come As You Are", "MTV Unplugged in New York", "Come As You Are", "Unplugged"),
        # The written title keeps the qualifier.
        ("Centerfield (Live)", "Premonition", "Centerfield (Live)", "Centerfield"),
        # Nothing the version lives in changes.
        ("Soulshine (Radio Edit)", "Soulshine", "Soulshine (Radio Edit)", "Soulshine"),
        # A song title is no version: "Live and Let Die" and "Take Five".
        ("Live and Let Die", "Red Rose Speedway", "Live and Let Die", "Live and Let Die"),
        ("Take Five", "Jazz Classics", "Take Five", "Time Out"),
        ("Deliver Me", "Lively Hits", "Deliver Me", "Studio Album"),
    ],
)
def test_a_version_the_written_values_keep_is_no_change(
    title: str, album: str, written_title: str, written_album: str
) -> None:
    assert (
        written_version_changes(
            _values(title=written_title, album=written_album),
            title=title,
            album=album,
            path=Path("M:/Music/Artist - Song.mp3"),
        )
        == ()
    )


def test_a_concert_album_title_and_a_remix_research_finding_are_versions() -> None:
    unplugged = written_version_changes(
        _values(title="Come As You Are", album="Nevermind"),
        title="Come As You Are",
        album="MTV Unplugged in New York",
    )
    assert [(change.version, change.evidence) for change in unplugged] == [("live", "album")]
    remix = written_version_changes(
        _values(title="Going Out of My Head", album="Better Living Through Chemistry"),
        title="Going Out Of My Head",
        album="Greatest Hits & Remixes",
        research_versions=("mix",),
    )
    assert [(change.version, change.evidence) for change in remix] == [("mix", "research")]
    # A remix album title alone is not the research's finding (a hits-and-remixes set also
    # holds the originals): Full Auto's own album rule needs the word or research.
    assert (
        written_version_changes(
            _values(title="Going Out of My Head", album="Better Living Through Chemistry"),
            title="Going Out Of My Head",
            album="Greatest Hits & Remixes",
        )
        == ()
    )


def test_the_shared_version_words_match_full_autos_source_version_rule() -> None:
    assert album_names_source_version("Live Scenes From New York")
    assert album_names_source_version("Let It Be... Naked")
    assert not album_names_source_version("Lively Hits")
    assert title_qualifier_names_source_version("Centerfield [live]")
    assert title_qualifier_names_source_version("Soulshine (Radio Edit)")
    assert not title_qualifier_names_source_version("Live and Let Die")
    assert not title_qualifier_names_source_version("Take Five")
    assert source_version_words("The Basement Sessions") == {"session"}
    assert source_version_words("Re-Recorded Hits: Remix Edition") == {"rerecord", "mix"}
    assert qualifier_version_words("Song (Take 3)") == {"take"}
    assert qualifier_version_words("Live Forever") == frozenset()


# --- the date rule ----------------------------------------------------------------------------


def test_a_kept_compilation_year_later_than_the_album_is_doubted() -> None:
    values = _values(
        title="2000 Miles", artist="The Pretenders", album="Learning to Crawl", date="2007"
    )
    [doubt] = written_value_doubts(
        values, release=_release("Learning to Crawl", "1983"), source_date="2007"
    )
    assert doubt.document() == {
        "field": "date",
        "value": "2007",
        "why": (
            'kept the file\'s own date, later than the first release of "Learning to Crawl" '
            "(1983) that research gave for it"
        ),
    }
    assert doubt.sentence.startswith('date "2007" kept the file\'s own date')


@pytest.mark.parametrize(
    ("date", "source_date", "release"),
    [
        ("1983", "1983", "1983"),  # the album's own year
        ("1983-06", "2007", "1983"),  # research's date was written, not the file's
        ("2007", None, "1983"),  # the file had no date: the write did not keep one
        ("1983", "1983", "1984"),  # earlier than research's date
        ("2007", "2007", None),  # research gave no date
    ],
)
def test_dates_that_are_not_a_kept_later_year_are_not_doubted(
    date: str, source_date: str | None, release: str | None
) -> None:
    values = _values(album="Learning to Crawl", date=date)
    assert (
        written_value_doubts(
            values, release=_release("Learning to Crawl", release), source_date=source_date
        )
        == ()
    )


def test_only_research_of_the_written_album_dates_it() -> None:
    values = _values(album="Learning to Crawl", date="2007")
    # Another album's research, or the carried values of a twin that followed a twin.
    assert (
        written_value_doubts(values, release=_release("Christmas Hits", "1983"), source_date="2007")
        == ()
    )
    assert (
        written_value_doubts(
            values,
            release=_release("Learning to Crawl", "2007", provider=WRITTEN_TWIN_PROVIDER),
            source_date="2007",
        )
        == ()
    )
    assert written_value_doubts(values, release=None, source_date="2007") == ()


# --- a twin of a twin -------------------------------------------------------------------------

_SIZE = 4_000_000
_START = "a" * 64
_T0 = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)


@dataclass
class _Copy:
    id: int = 9
    path: Path = Path("M:/Music/Copies/The Pretenders - 2000 Miles-Copy(2).mp3")
    size_bytes: int = _SIZE
    modified_time_ns: int = 1
    title: str | None = "2000 Miles"
    artist: str | None = "The Pretenders"
    album: str | None = "Christmas Hits"
    album_artist: str | None = "Various Artists"
    date: str | None = "2007"
    genre: str | None = None
    composer: str | None = None
    producer: str | None = None
    publisher: str | None = None
    track_number: int | None = 10
    track_total: int | None = 10
    disc_number: int | None = 1
    disc_total: int | None = 1


@dataclass
class _History:
    events: list[ByteEvent] = field(default_factory=list)
    decision_facts: dict[str, DecisionFacts] = field(default_factory=dict)
    candidates: dict[str, CandidateFacts] = field(default_factory=dict)

    def events_from(self, size_bytes: int, sha256: str) -> tuple[ByteEvent, ...]:
        return tuple(event for event in self.events if event.before.key == (size_bytes, sha256))

    def decisions(self, decision_ids: Iterable[str]) -> dict[str, DecisionFacts]:
        return {key: self.decision_facts[key] for key in decision_ids if key in self.decision_facts}

    def candidate(self, candidate_id: str) -> CandidateFacts | None:
        return self.candidates.get(candidate_id)

    def inventory_path(self, inventory_record_id: int) -> str | None:
        return f"M:/Music/{inventory_record_id}.mp3"


def _twin_write(
    history: _History, *, record: int, when: datetime, provider: str, original: str
) -> None:
    decision_id = f"decision-{record}"
    candidate_id = f"candidate-{record}"
    history.decision_facts[decision_id] = DecisionFacts(
        id=decision_id,
        inventory_record_id=record,
        candidate_id=candidate_id,
        decision="approved",
        origin="full_auto",
        decided_at=when,
        reason=None,
    )
    history.candidates[candidate_id] = CandidateFacts(
        id=candidate_id,
        inventory_record_id=record,
        provider=provider,
        provider_recording_id="recording",
        provider_release_id=None,
        release_group_id="group",
        album="Learning to Crawl",
        edition=None,
        source_url=None,
        scoring_policy_version="deep-v12-earliest_album-primary_only-feat",
        release_date=original,
        original_release_date=original,
    )
    history.events.append(
        ByteEvent(
            kind="metadata",
            operation_id=f"op-{record}",
            occurred_at=when,
            order=record,
            inventory_record_id=record,
            before=ByteState(_SIZE, _START, f"M:/Music/{record}.mp3"),
            after=ByteState(_SIZE, f"{record}" * 64, f"M:/Music/{record}.mp3"),
            decision_id=decision_id,
            candidate_id=None,
            managed_values={
                "title": "2000 Miles",
                "artist": "The Pretenders",
                "album": "Learning to Crawl",
                "album_artist": "The Pretenders",
                "date": "2007",
                "track_number": 10,
                "track_total": 10,
                "disc_number": 1,
                "disc_total": 1,
            },
        )
    )


def test_a_twin_that_followed_a_twin_is_dated_by_the_researched_twin() -> None:
    """Pretenders: Copy(1) followed an earlier twin days later; a third copy then sees
    Copy(1) as its latest twin, whose candidate only carries the written 2007."""

    history = _History()
    _twin_write(history, record=3, when=_T0, provider="musicbrainz-deep-research", original="1983")
    _twin_write(
        history,
        record=5,
        when=_T0 + timedelta(days=5),
        provider=WRITTEN_TWIN_PROVIDER,
        original="2007",
    )

    twin = written_twin_in_history(history, _Copy(), (_SIZE, _START))

    assert twin is not None and twin.inventory_record_id == 5
    assert twin.release is not None and twin.release.provider == "musicbrainz-deep-research"
    [doubt] = written_value_doubts(twin.values, release=twin.release, source_date="2007")
    assert doubt.field == "date"


# --- research of the copy's bytes -------------------------------------------------------------


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def _seed(tmp_path: Path, name: str) -> tuple[UatSeedResult, AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    return seeded, AutomationService.open(seeded.app_paths)


def _copy(
    service: AutomationService, seeded: UatSeedResult, name: str = "Synthetic Source.mp3"
) -> Path:
    copy = seeded.media_directory / "copy" / name
    copy.parent.mkdir()
    shutil.copyfile(seeded.source_path, copy)
    service.scan(selected_files=[copy])
    FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(copy)
    return copy


def _research(service: AutomationService, path: Path) -> None:
    IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
    ).identify(path)


def _candidate(service: AutomationService, seeded: UatSeedResult, **values: Any) -> None:
    with service.session_factory.begin() as session:
        session.execute(
            update(IdentificationCandidateModel)
            .where(IdentificationCandidateModel.id == seeded.candidate_id)
            .values(**values)
        )


def _write_twin(
    service: AutomationService,
    seeded: UatSeedResult,
    *,
    decision_origin: str,
    written_date: str | None = None,
) -> None:
    service.approve(
        seeded.source_path,
        seeded.candidate_id,
        decision_origin=decision_origin,  # type: ignore[arg-type]
        written_date=written_date,
    )
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    service.execute_review_apply(
        seeded.source_path,
        seeded.candidate_id,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
    )


def _full_auto(
    service: AutomationService, seeded: UatSeedResult, path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
        }
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(
        service,
        "discover_artwork",
        lambda *_a, **_k: {"recommended_candidate": None, "candidates": []},
    )
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    preview = service.preview_full_auto([path])
    result = service.execute_full_auto([path], confirmation_id=str(preview["confirmation_id"]))
    assert result["failed_count"] == 0, result["items"]
    return dict(result["items"][0])


_LIVE_NAME = "MP3 Cleaner UAT - Synthetic Source [live].mp3"


def test_full_auto_holds_a_live_copy_whose_full_auto_twin_wrote_a_studio_album(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-live-name")
    try:
        copy = _copy(service, seeded, _LIVE_NAME)
        _write_twin(service, seeded, decision_origin="full_auto")
        _research(service, copy)
        lookup = service.invoke("library.written_twins.lookup", {"paths": [str(copy)]})
        original = copy.read_bytes()

        item = _full_auto(service, seeded, copy, monkeypatch)
        review = {row["path"]: row for row in service.list_review()["items"]}[str(copy)]
    finally:
        service.close()

    assert item["outcome"] == "manual_release_review", item
    assert item["requires_attention"] is True
    assert item["recovery_classification"] == {
        "reason": "written_twin_version_changed",
        "written_twin_path": str(seeded.source_path),
        "version_changes": [{"version": "live", "evidence": "file name", "value": _LIVE_NAME}],
    }
    assert any(
        f'its file name "{_LIVE_NAME}" names a live version' in warning
        and "stays in Review" in warning
        for warning in item["warnings"]
    )
    assert copy.read_bytes() == original  # nothing written
    assert review["provider"] == WRITTEN_TWIN_PROVIDER
    [entry] = lookup["items"]
    assert entry["held_for_version_change"] is True
    assert entry["version_changes"] == [
        {"version": "live", "evidence": "file name", "value": _LIVE_NAME}
    ]
    assert entry["held_for_value_doubts"] is False


def test_a_reviewers_twin_is_followed_by_a_live_named_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-live-reviewer")
    try:
        copy = _copy(service, seeded, _LIVE_NAME)
        _write_twin(service, seeded, decision_origin="manual")
        _research(service, copy)
        lookup = service.invoke("library.written_twins.lookup", {"paths": [str(copy)]})

        item = _full_auto(service, seeded, copy, monkeypatch)
    finally:
        service.close()

    [entry] = lookup["items"]
    assert entry["version_changes"] != []  # reported, but a reviewer's answer stands
    assert entry["held_for_version_change"] is False
    assert item["outcome"] == "applied", item
    assert item["written_twin"]["decision_origin"] == "manual"
    tags = inspect_mp3(Path(item.get("target_path") or copy)).metadata
    assert tags.album == "Synthetic Verified Album"


def test_full_auto_holds_a_copy_whose_bytes_research_found_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-live-research")
    try:
        copy = _copy(service, seeded)
        # The twin's own research (of exactly these bytes) marked its studio proposal.
        _candidate(
            service,
            seeded,
            query_summary=f"Deep Research of the file. {LIVE_SOURCE_MARKER}.",
        )
        _write_twin(service, seeded, decision_origin="full_auto")
        _research(service, copy)

        item = _full_auto(service, seeded, copy, monkeypatch)
    finally:
        service.close()

    assert item["outcome"] == "manual_release_review", item
    assert item["recovery_classification"]["reason"] == "written_twin_version_changed"
    assert item["recovery_classification"]["version_changes"] == [
        {"version": "live", "evidence": "research", "value": "Synthetic Source Album"}
    ]


def test_full_auto_holds_a_copy_whose_twin_kept_a_later_date_than_its_album(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-later-date")
    try:
        copy = _copy(service, seeded)
        _candidate(service, seeded, release_date="1983", original_release_date="1983")
        # The approval kept the file's 2007 (the copy's own date tag, the twin's before it).
        _write_twin(service, seeded, decision_origin="full_auto", written_date="2007")
        with service.session_factory.begin() as session:
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.path == str(copy))
                .values(date="2007", year=2007)
            )
        _research(service, copy)
        lookup = service.invoke("library.written_twins.lookup", {"paths": [str(copy)]})
        original = copy.read_bytes()

        item = _full_auto(service, seeded, copy, monkeypatch)
    finally:
        service.close()

    assert item["outcome"] == "manual_release_review", item
    assert item["recovery_classification"] == {
        "reason": "written_twin_values_doubtful",
        "written_twin_path": str(seeded.source_path),
        "doubtful_values": [
            {
                "field": "date",
                "value": "2007",
                "why": (
                    "kept the file's own date, later than the first release of \"Synthetic "
                    'Verified Album" (1983) that research gave for it'
                ),
            }
        ],
    }
    assert copy.read_bytes() == original
    [entry] = lookup["items"]
    assert entry["held_for_value_doubts"] is True
    assert entry["held_for_version_change"] is False


def test_research_summaries_read_only_runs_of_the_copys_bytes(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "twin-research-summaries")
    try:
        _candidate(service, seeded, query_summary=f"x {REMIX_SOURCE_MARKER} y")
        with service.session_factory() as session:
            repository = WrittenTwinRepository(session)
            record = service._inventory_records([seeded.source_path], maximum=1)[0]
            markers = (LIVE_SOURCE_MARKER, REMIX_SOURCE_MARKER)
            found = repository.research_summaries(
                record.id, source_size_bytes=seeded.source_size_bytes, markers=markers
            )
            other_size = repository.research_summaries(
                record.id, source_size_bytes=seeded.source_size_bytes + 1, markers=markers
            )
            too_late = repository.research_summaries(
                record.id,
                source_size_bytes=seeded.source_size_bytes,
                researched_before=datetime(2000, 1, 1, tzinfo=UTC),
                markers=markers,
            )
            nothing_wanted = repository.research_summaries(
                record.id, source_size_bytes=seeded.source_size_bytes, markers=()
            )
    finally:
        service.close()

    assert len(found) == 1 and REMIX_SOURCE_MARKER in found[0]
    assert other_size == () and too_late == () and nothing_wanted == ()
