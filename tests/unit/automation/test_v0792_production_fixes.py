"""0.7.92: a review's findings and their follow-up.

* damaged or concatenated files: a decoded length far longer than the header (duration_mismatch)
  in the domain, research, Review, the audit and Full Auto;
* a Various Artists soundtrack whose candidate has no album artist;
* a file name's misspelled credit and typographic dashes;
* ruling bn after the Library's album spelling;
* the fourth guard of the agreement shortcut (a later hits, budget or reissue compilation);
* the follow-up: gone files are no copies or twins, aligned fingerprints, placeholder values and
  ``library.approved_placeholders.audit``.

Synthetic data and the UAT sandbox only.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, update
from tests.temporary_inventory import temporary_inventory
from tests.unit.application.test_v0784_curation_rules import (
    _Catalog,
    _NoCatalogs,
    _recording,
    _release,
)
from tests.unit.automation.test_v0777_full_auto_release_rules import _facts, _twin
from tests.unit.automation.test_v0784_curation_rules_interfaces import _CONTEXT, _candidate

from beatneat.application.audio_integrity import AUDIT_VERSION, audit_version_current
from beatneat.application.credit_spelling import (
    LibraryArtistSpellings,
    credit_from_file_name,
    library_credit_spelling,
    near_library_spelling,
)
from beatneat.application.deep_research_service import (
    DeepResearchService,
    _is_later_hits_compilation,
    _library_copy_settles,
    curation_rules_0792_may_change,
)
from beatneat.application.library_copies import ApprovedCopy, approved_copies
from beatneat.application.release_identity import candidate_is_various_artists_release
from beatneat.application.release_policy import (
    DURATION_MISMATCH_MARKER,
    HITS_BONUS_DISC_EDITION_MARKER,
    HITS_BONUS_DISC_REVIEW_MARKER,
    HITS_COMPILATION_LEAD_MARKER,
    NEAR_MATCH_MIX_MARKER,
    NEAR_MATCH_MIX_REVIEW_MARKER,
    RERECORDING_OWN_ALBUM_MARKER,
    SOUNDTRACK_ORIGINAL_KEPT_MARKER,
    SOUNDTRACK_RERECORDING_UNDECIDED_MARKER,
    SPLIT_SINGLE_MARKER,
    THEMES_COLLECTION_ALBUM_MARKER,
    VA_ORIGINAL_MARKER,
    AlbumChoicePolicy,
    various_artists_release_credit,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.application.written_twin import written_twin_rule_conflicts
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import (
    AutomationService,
    _full_auto_candidate_has_canonical_original_release,
    _FullAutoExpectedOutcome,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.chromaprint import compress_fingerprint
from beatneat.domain.curation_rules_0792 import (
    is_hits_compilation_title,
    is_placeholder_album,
    is_placeholder_date,
)
from beatneat.domain.duration import (
    duration_anomaly_phrase,
    duration_mismatch,
    review_duration_comparison,
)
from beatneat.domain.identification import CandidateProposal

pytestmark = pytest.mark.allow_loopback

_NOW = datetime(2026, 10, 31, tzinfo=UTC)


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0792-production-fixes")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


# ---- finding 1: damaged or concatenated files ---


@pytest.mark.parametrize(
    ("header", "decoded", "estimate", "mismatch"),
    [
        (259.0, 1035.0, None, True),  # 4:19 against 17:15
        (306.0, 1227.0, None, True),  # 5:06 against 20:27
        (196.0, 788.0, None, True),  # 3:16 against 13:08
        (1035.0, 259.0, None, False),  # a header that claims more: the unreliable header
        (240.0, 245.0, None, False),  # encoder padding
        (240.0, 270.0, None, False),  # within 15 % of the decoded length
        (259.0, 1035.0, 1035.0, False),  # counted frames; fpcalc repeats the header's estimate
        (259.0, 1035.0, 259.0, True),  # counted frames; the audio decodes far longer
        (None, 1035.0, None, False),
    ],
)
def test_duration_mismatch(
    header: float | None, decoded: float | None, estimate: float | None, mismatch: bool
) -> None:
    assert duration_mismatch(header, decoded, header_estimate=estimate) is mismatch


def test_review_names_a_damaged_or_concatenated_file() -> None:
    comparison = review_duration_comparison(
        evidence_summary="Local duration 259.0 s; expected 258.0 s; difference 1.0 s.",
        header_seconds=259.0,
        decoded_seconds=1035.0,
    )
    assert comparison is not None and comparison.kind == "mismatch"
    assert (comparison.local_seconds, comparison.header_seconds) == (1035.0, 259.0)
    phrase = duration_anomaly_phrase(comparison)
    assert phrase is not None
    assert "damaged or concatenated" in phrase and "259 s" in phrase and "1035 s" in phrase
    # The bogus first frame (a header that claims more) stays the unreliable header.
    header = review_duration_comparison(
        evidence_summary=None, header_seconds=2692.9, decoded_seconds=477.8
    )
    assert header is not None and header.kind == "header"


def test_the_v6_audit_rechecks_only_the_files_whose_lengths_disagree() -> None:
    assert AUDIT_VERSION == "media-structural-v9"
    assert audit_version_current(AUDIT_VERSION, None, duration_seconds=259, decoded_seconds=1035)
    assert audit_version_current(
        "media-structural-v6", None, duration_seconds=259, decoded_seconds=1035
    )
    assert audit_version_current(
        "media-structural-v5", None, duration_seconds=240, decoded_seconds=241
    )
    assert not audit_version_current(
        "media-structural-v5", None, duration_seconds=259, decoded_seconds=1035
    )
    # 0.7.85's rule: a v4 audit of a counted file is stale anyway.
    assert not audit_version_current(
        "media-structural-v4", 300.0, duration_seconds=240, decoded_seconds=241
    )


def _research_damaged(policy: AlbumChoicePolicy | None = None) -> tuple[list[Any], str]:
    catalog = _Catalog(
        _recording(
            92, "Ready Steady Go", "Test Act",
            _release("Ready Steady Go", "1984", credit="Test Act"), duration_ms=259_000,
        )
    )  # fmt: skip
    with temporary_inventory() as (root, factory):
        path = root / "Test Act - Ready Steady Go.mp3"
        with factory() as session:
            repository = InventoryRepository(session)
            record = repository.upsert_discovered_file(
                path=path, size_bytes=4096, modified_time_ns=1, status="ok"
            )
            repository.mark_inspected(
                path=path, status="ok", error_message=None, title="Ready Steady Go",
                artist="Test Act", album="Hits", album_artist="Test Act", track_number=1,
                track_total=12, disc_number=None, disc_total=None, year=None, date=None, genre=None,
                artwork_count=1, duration_seconds=259.0, bitrate=192000, sample_rate=44100,
                channels=2,
            )  # fmt: skip
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="fingerprint",
                duration_seconds=1035.0,
                generated_at=_NOW,
            )
            session.commit()
        outcome = DeepResearchService(
            session_factory=factory,
            musicbrainz=catalog,
            original_album_web=_NoCatalogs(),  # type: ignore[arg-type]
            now=lambda: _NOW,
            album_choice_policy=policy or AlbumChoicePolicy(),
        ).identify(path)
        with factory() as session:
            candidates = IdentificationReviewRepository(session).list_current_candidates(
                path, limit=10
            )
        return sorted(candidates, key=lambda item: item.rank or 99), outcome.summary


def test_research_marks_a_damaged_file_and_compares_the_header() -> None:
    candidates, summary = _research_damaged()

    assert candidates
    assert all(DURATION_MISMATCH_MARKER in item.query_summary for item in candidates)
    # The header's length (the first recording's) matched the 259 s recording.
    assert candidates[0].album == "Ready Steady Go"
    assert "damaged or contains joined recordings" in summary


def test_decoded_length_researches_as_before() -> None:
    candidates, _summary = _research_damaged(AlbumChoicePolicy(duration_mismatch="decoded_length"))

    assert not any(DURATION_MISMATCH_MARKER in item.query_summary for item in candidates)


def test_full_auto_holds_a_damaged_file(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0792-damaged")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory() as session:
            session.execute(
                update(InventoryRecordModel).values(
                    duration_seconds=259.0, fingerprint_duration_seconds=1035.0
                )
            )
            session.commit()
        with pytest.raises(_FullAutoExpectedOutcome) as raised:
            service._full_auto_release_rules_gate(seeded.source_path, seeded.candidate_id)
        assert (raised.value.classification or {})["reason"] == "duration_mismatch"
        service.update_settings({"duration_mismatch_hold": "decoded_length"})
        try:
            service._full_auto_release_rules_gate(seeded.source_path, seeded.candidate_id)
        except _FullAutoExpectedOutcome as other:
            assert (other.classification or {}).get("reason") != "duration_mismatch"
    finally:
        service.close()


# ---- Full Auto and the rulings' markers ---


@pytest.mark.parametrize(
    "marker",
    [
        NEAR_MATCH_MIX_REVIEW_MARKER,
        HITS_BONUS_DISC_REVIEW_MARKER,
        SOUNDTRACK_RERECORDING_UNDECIDED_MARKER,
        HITS_COMPILATION_LEAD_MARKER,
    ],
)
def test_the_moderate_markers_hold_the_proposal(marker: str) -> None:
    assert _full_auto_candidate_has_canonical_original_release(_candidate(), **_CONTEXT)
    assert not _full_auto_candidate_has_canonical_original_release(_candidate(marker), **_CONTEXT)


@pytest.mark.parametrize(
    "marker",
    [
        NEAR_MATCH_MIX_MARKER,
        THEMES_COLLECTION_ALBUM_MARKER,
        SPLIT_SINGLE_MARKER,
        HITS_BONUS_DISC_EDITION_MARKER,
        SOUNDTRACK_ORIGINAL_KEPT_MARKER,
        RERECORDING_OWN_ALBUM_MARKER,
    ],
)
def test_the_informational_markers_leave_the_usual_gates(marker: str) -> None:
    assert _full_auto_candidate_has_canonical_original_release(_candidate(marker), **_CONTEXT)


# ---- finding 2: a Various Artists soundtrack without an album artist ---


def test_a_release_credited_to_various_artists() -> None:
    assert various_artists_release_credit(
        _release("Animal House", "1978", "Soundtrack", credit="Various Artists")
    )
    assert not various_artists_release_credit(
        _release("Magnolia", "1999", "Soundtrack", credit="Aimee Mann")
    )


def _candidate_row(
    factory: Any,
    folder: Path,
    *,
    summary: str = "Chromaprint matched an AcoustID recording.",
    secondary: tuple[str, ...] = ("Soundtrack",),
    credit: str | None = "Various Artists",
) -> str:
    release_id = str(uuid.uuid4())
    recording_id = str(uuid.uuid4())
    with factory() as session:
        repository = InventoryRepository(session)
        path = folder / release_id / "Shout.mp3"
        record = repository.upsert_discovered_file(
            path=path, size_bytes=1, modified_time_ns=1, status="ok"
        )
        work = IdentificationWorkRepository(session)
        attached = work.attach_fingerprint(
            inventory_record_id=record.id,
            fingerprint_payload="fingerprint",
            duration_seconds=200.0,
            generated_at=_NOW,
        )
        run = work.begin_identification_run(
            inventory_record_id=record.id,
            resolver_version="test",
            scoring_policy_version="test",
            now=_NOW,
        )
        job = work.enqueue_provider_lookup(
            fingerprint_id=attached.id,
            identification_run_id=run.id,
            provider="musicbrainz",
            lookup_kind="recording",
            lookup_identity=recording_id,
            request_summary="recording",
            now=_NOW,
        )
        release: dict[str, Any] = {
            "release_id": release_id,
            "title": "National Lampoon's Animal House",
            "secondary_types": list(secondary),
            "primary_type": "Album",
        }
        if credit is not None:
            release["artist_credit"] = credit
        work.store_provider_result(
            identification_run_id=run.id,
            provider_lookup_job_id=job.id,
            provider="musicbrainz",
            result_kind="recording",
            external_id=recording_id,
            payload={"recording_id": recording_id, "title": "Shout", "releases": [release]},
            from_cache=False,
            retrieved_at=_NOW,
        )
        candidate_id = str(uuid.uuid4())
        session.add(
            IdentificationCandidateModel(
                id=candidate_id,
                inventory_record_id=record.id,
                identification_run_id=run.id,
                provider="acoustid+musicbrainz",
                provider_recording_id=recording_id,
                provider_release_id=release_id,
                title="Shout",
                artist="Otis Day and the Knights",
                album="National Lampoon's Animal House",
                confidence_score=0.9,
                rank=1,
                status="proposed",
                query_summary=summary,
                retrieved_at=_NOW,
            )
        )
        session.commit()
    return candidate_id


def test_the_decided_release_is_a_various_artists_soundtrack() -> None:
    with temporary_inventory() as (folder, factory), factory() as session:
        assert candidate_is_various_artists_release(session, _candidate_row(factory, folder))
        assert not candidate_is_various_artists_release(
            session, _candidate_row(factory, folder, credit="Aimee Mann")
        )
        assert not candidate_is_various_artists_release(
            session, _candidate_row(factory, folder, secondary=())
        )
        # A payload stored before 0.7.92 has no credit: the file's own VA album artist decides.
        old = _candidate_row(factory, folder, credit=None)
        assert not candidate_is_various_artists_release(session, old)
        assert candidate_is_various_artists_release(
            session, old, current_album_artist="Various Artists"
        )
        # Research's own summary of a VA original.
        summary = (
            'its earliest official release is the soundtrack "X" (1978), taken as the original '
            'album with album artist "Various Artists"'
        )
        assert candidate_is_various_artists_release(
            session, _candidate_row(factory, folder, summary=summary, credit=None)
        )


def test_the_write_takes_various_artists_for_such_a_release(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "_various_artists_release", lambda *_args: True)
    value, _locked = service._decision_album_artist(
        current_artist="Otis Day and the Knights",
        current_album_artist="Otis Day and the Knights",
        decision_album="National Lampoon's Animal House",
        researched=SimpleNamespace(  # type: ignore[arg-type]
            album="National Lampoon's Animal House", album_artist=None, provider="acoustid"
        ),
        artist="Otis Day and the Knights",
        finish=False,
        candidate_id="candidate",
    )
    assert value == "Various Artists"
    monkeypatch.setattr(service, "_various_artists_release", lambda *_args: False)
    performer, _locked = service._decision_album_artist(
        current_artist="Otis Day and the Knights",
        current_album_artist=None,
        decision_album="National Lampoon's Animal House",
        researched=SimpleNamespace(  # type: ignore[arg-type]
            album="National Lampoon's Animal House", album_artist=None, provider="acoustid"
        ),
        artist="Otis Day and the Knights",
        finish=False,
        candidate_id="candidate",
    )
    assert performer == "Otis Day and the Knights"


# ---- finding 3: file-name misspellings and typographic credits ---


def test_a_file_name_misspelling_takes_the_librarys_spelling() -> None:
    spellings = LibraryArtistSpellings.of(album_artists=["Bob Seger"], artists=["Bob Seger"])
    assert near_library_spelling("Bob Seeger", spellings) == "Bob Seger"
    # Or the file's own tags (the Plex name).
    assert near_library_spelling("Bob Seeger", LibraryArtistSpellings(), ["Bob Seger"]) == (
        "Bob Seger"
    )
    assert near_library_spelling("Bob Seger", spellings) is None  # known as spelled
    assert near_library_spelling("Elvis Costello", spellings) is None  # nothing close
    two = LibraryArtistSpellings.of(album_artists=["Bob Seger", "Bob Seeker"])
    assert near_library_spelling("Bob Seeger", two) is None  # ambiguous
    assert near_library_spelling("Abba", LibraryArtistSpellings.of(["Abbo"])) is None  # too short


def test_which_credits_come_from_a_file_name() -> None:
    path = Path("Bob Seeger - Night Moves.mp3")
    assert credit_from_file_name("Filename only · Deep Research fallback", "Bob Seeger", path)
    assert credit_from_file_name("deezer-catalog", "Bob Seeger", path)
    assert not credit_from_file_name("deezer-catalog", "Bob Seger", path)
    assert not credit_from_file_name("musicbrainz-deep-research", "Bob Seeger", path)
    assert not credit_from_file_name("manual-values", "Bob Seeger", path)


def test_typographic_dashes_take_the_librarys_hyphen() -> None:
    dashed = "Artist " + chr(0x2013) + " Other"
    converged = library_credit_spelling(dashed, LibraryArtistSpellings())
    assert converged is not None and (converged.value, converged.source) == (
        "Artist - Other",
        "dash",
    )
    # The Library's own spelling of that identity wins.
    kept = library_credit_spelling(dashed, LibraryArtistSpellings.of([dashed]))
    assert kept is not None and kept.value == dashed


# ---- ruling bn after the Library's album spelling ---


def test_the_librarys_album_spelling_never_brings_back_an_orchestra_credit(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0792-plain")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory() as session:
            record = session.scalar(select(InventoryRecordModel))
            assert record is not None
            for index in range(3):
                peer = Path(record.path).with_name(f"peer-{index}.mp3")
                session.add(
                    InventoryRecordModel(
                        path=str(peer),
                        normalized_path=str(peer).casefold().replace("\\", "/"),
                        filename=peer.name,
                        size_bytes=1,
                        modified_time_ns=1,
                        status="ok",
                        discovered_at=record.discovered_at,
                        album="Synthetic Verified-Album",
                        album_artist="MP3 Cleaner UAT with The Test Orchestra",
                        artist="MP3 Cleaner UAT",
                        title=f"Peer {index}",
                        artwork_count=0,
                    )
                )
            session.commit()
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
        )
        written = inspect_mp3(seeded.source_path).metadata
        assert written.album_artist == "MP3 Cleaner UAT"
    finally:
        service.close()


# ---- finding 4: the fourth guard of the agreement shortcut ---


def _compilation(album: str = "Pure 80's", date: str = "2001") -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="recording",
        provider_release_id="release",
        title="Don't You Want Me",
        artist="The Human League",
        album=album,
        release_group_id="group",
        release_date=date,
        original_release_date=date,
        edition=None,
        source_url=None,
        confidence_score=0.9,
        rank=1,
        query_summary=(
            f'its earliest official release is the compilation "{album}" ({date}), taken as the '
            f'original album with album artist "Various Artists"; {VA_ORIGINAL_MARKER}.'
        ),
        retrieved_at=_NOW,
        album_artist="Various Artists",
    )


def test_hits_compilation_titles() -> None:
    for title in ("Pure 80's", "Now 12", "Smash Hits", "The 60s", "Gold Classics"):
        assert is_hits_compilation_title(title), title
    for title in ("Dare", "Buffy the Vampire Slayer: The Album", "Days of Thunder"):
        assert not is_hits_compilation_title(title), title


def test_a_later_hits_compilation_is_flagged() -> None:
    inventory = SimpleNamespace(
        path=Path("M:/Music/The Human League - Don't You Want Me.mp3"), year=None, date=None
    )
    # The title's decade ended before the compilation came out.
    assert _is_later_hits_compilation(_compilation(), inventory, ())  # type: ignore[arg-type]
    # A VA compilation of the song's own year is not later.
    assert not _is_later_hits_compilation(  # type: ignore[arg-type]
        _compilation("Smash Hits 1981", "1981"), inventory, ()
    )
    # Not Various Artists: the act's own collection follows its own rules.
    own = replace(_compilation(), album_artist="The Human League", query_summary="x.")
    assert not _is_later_hits_compilation(own, inventory, ())  # type: ignore[arg-type]


def test_research_never_lets_tags_settle_a_later_hits_compilation() -> None:
    copy = ApprovedCopy(
        path="copy.mp3", artist="The Human League", title="Don't You Want Me",
        album="Pure 80's", recording_id=None, release_group_id="group", fingerprint_matches=True,
        album_artist="Various Artists",
    )  # fmt: skip
    marked = replace(
        _compilation(),
        query_summary=f"{_compilation().query_summary} {HITS_COMPILATION_LEAD_MARKER}",
    )
    assert _library_copy_settles(_compilation(), copy) is True
    assert not _full_auto_candidate_has_canonical_original_release(
        _candidate(HITS_COMPILATION_LEAD_MARKER), **_CONTEXT
    )
    assert HITS_COMPILATION_LEAD_MARKER in marked.query_summary


def test_a_twin_written_on_a_hits_compilation_is_never_carried() -> None:
    summary = (
        'Deep Research ...; its earliest official release is the compilation "Pure 80\'s" '
        '(2001), taken as the original album with album artist "Various Artists" '
        f"(original-album verification v18); {VA_ORIGINAL_MARKER}. Human review remains required."
    )
    twin = replace(
        _twin(album="Pure 80's", album_artist="Various Artists", date="2001"),
        release=_facts(summary, album="Pure 80's"),
    )
    rules = {conflict.rule for conflict in written_twin_rule_conflicts(twin)}
    assert "hits_compilation_album" in rules
    soundtrack = replace(
        twin, values=replace(twin.values, album="Days of Thunder (Original Soundtrack)")
    )
    assert "hits_compilation_album" not in {
        conflict.rule for conflict in written_twin_rule_conflicts(soundtrack)
    }


def test_resolver_37_researches_a_later_hits_compilation_lead_again() -> None:
    lead = SimpleNamespace(
        provider="musicbrainz-deep-research", album="Pure 80's", album_artist="Various Artists",
        query_summary="x.", rank=1,
    )  # fmt: skip
    assert curation_rules_0792_may_change([lead])
    plain = SimpleNamespace(**{**vars(lead), "album": "Dare", "album_artist": None})
    assert not curation_rules_0792_may_change([plain])
    damaged = SimpleNamespace(
        duration_seconds=259.0, fingerprint_duration_seconds=1035.0, header_duration_seconds=None
    )
    assert curation_rules_0792_may_change([plain], damaged)


# ---- the follow-up: gone files, aligned fingerprints, placeholders ---


def _print(seed: int, lead_in: int = 0) -> str:
    generator = random.Random(seed)
    items = [generator.getrandbits(32) for _index in range(600)]
    noise = random.Random(seed + 7)
    shifted = [noise.getrandbits(32) for _index in range(lead_in)] + items
    return compress_fingerprint(shifted[:600], algorithm=1)


def _library(tmp_path: Path, copies: list[dict[str, Any]]) -> tuple[Any, int]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        repository = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        ids = []
        for index, values in enumerate([{"fingerprint": _print(1)}, *copies]):
            path = tmp_path / f"file-{index}.mp3"
            record = repository.upsert_discovered_file(
                path=path, size_bytes=1, modified_time_ns=1, status="ok"
            )
            repository.mark_inspected(
                path=path, status="ok", error_message=None, title="Energy", artist="Devone",
                album=values.get("album", "Energy"), album_artist=values.get("album_artist"),
                track_number=1, track_total=10, disc_number=None, disc_total=None, year=None,
                date=values.get("date"), genre=None, artwork_count=1, duration_seconds=200.0,
                bitrate=192000, sample_rate=44100, channels=2,
            )  # fmt: skip
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=values["fingerprint"],
                duration_seconds=200.0,
                generated_at=_NOW,
            )
            ids.append(record.id)
            if index:
                session.add(
                    IdentificationCandidateModel(
                        id=str(uuid.uuid4()),
                        inventory_record_id=record.id,
                        provider="musicbrainz-deep-research",
                        title="Energy",
                        artist="Devone",
                        album=values.get("album", "Energy"),
                        album_artist=values.get("album_artist"),
                        original_release_date=values.get("date"),
                        confidence_score=0.95,
                        rank=1,
                        status="applied",
                        query_summary="Deep Research.",
                        retrieved_at=_NOW,
                    )
                )
                if values.get("status"):
                    session.flush()
                    session.execute(
                        update(InventoryRecordModel)
                        .where(InventoryRecordModel.id == record.id)
                        .values(status=values["status"])
                    )
        session.commit()
    return factory, ids[0]


def _copies(factory: Any, inventory_id: int) -> tuple[ApprovedCopy, ...]:
    return approved_copies(
        factory,
        inventory_id=inventory_id,
        title="Energy",
        duration_seconds=200.0,
        fingerprint=_print(1),
    )


def test_gone_files_are_no_approved_copies(tmp_path: Path) -> None:
    factory, file_id = _library(
        tmp_path,
        [
            {"fingerprint": _print(1), "album": "Energy"},
            {"fingerprint": _print(1), "album": "Gone Album", "status": "unavailable"},
            {"fingerprint": _print(1), "album": "Missing Album", "status": "missing"},
        ],
    )
    assert [copy.album for copy in _copies(factory, file_id)] == ["Energy"]


def test_a_longer_lead_in_is_aligned_and_the_raw_score_kept(tmp_path: Path) -> None:
    factory, file_id = _library(tmp_path, [{"fingerprint": _print(1, lead_in=32)}])  # about 4 s

    (copy,) = _copies(factory, file_id)
    assert copy.fingerprint_matches
    assert copy.bit_error_rate is not None and copy.bit_error_rate < 0.05
    assert copy.alignment_seconds is not None and abs(copy.alignment_seconds) > 3.5
    assert copy.raw_bit_error_rate is not None and copy.raw_bit_error_rate > 0.3
    assert "unaligned" in copy.fingerprint_note()


def test_placeholder_values_are_missing_values(tmp_path: Path) -> None:
    for album in ("[Standalone Recordings]", "", "  ", "[non-album tracks]"):
        assert is_placeholder_album(album), album
    assert not is_placeholder_album("Energy")
    assert is_placeholder_date("1970-01-01") and not is_placeholder_date("1970-05-04")
    factory, file_id = _library(
        tmp_path,
        [{"fingerprint": _print(1), "album": "[Standalone Recordings]", "date": "1970-01-01"}],
    )
    (copy,) = _copies(factory, file_id)
    assert (copy.album, copy.date) == (None, None)


def test_the_placeholder_audit_on_every_interface(service: AutomationService) -> None:
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == record.id)
            .values(album="[Standalone Recordings]", album_artist=None, date="1970-01-01")
        )
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert candidate is not None
        candidate.status = "applied"
        session.commit()
        path = record.path
    result = service.invoke("library.approved_placeholders.audit", {})
    assert result["count"] == 1
    (item,) = result["items"]
    assert item["path"] == path
    assert item["reasons"] == ["placeholder_album", "missing_album_artist", "placeholder_date"]
    assert result["counts"]["placeholder_date"] == 1
    assert result["next_step"]["operation"] == "library.deep_research"
    assert result["media_changed"] is False
    capabilities = {
        entry["name"]: entry for entry in service.invoke("system.capabilities", {})["operations"]
    }
    assert "library.approved_placeholders.audit" in capabilities
    with pytest.raises(ValueError):
        service.invoke("library.approved_placeholders.audit", {"limit": 0})
