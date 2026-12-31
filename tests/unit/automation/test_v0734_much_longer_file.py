"""v0.7.34: a file much longer than the proposed recording is not strong without its fingerprint.

In a review (research on v0.7.33): #922 "Lou Rawls - World Of Trouble-Copy(1).mp3"
(441.6 s, tagged "The Legendary Lou Rawls", 1992) went strong on the full route for "Black and
Blue" (1963), whose recording 53252a8d is 191.5 s; its duration_integrity evidence said "Material
duration anomaly ... +250.2 s (130.7% longer)" and no fingerprint confirmed it. Search had also
found the act's 442 s recording d9c69a11 (on "The Legendary Lou Rawls"), and the 0.7.9 edit
identity lent its 0.99 to the album recording, as if the file were an edit of it.

Since 0.7.34 research lends no identity to a recording the file is more than 1.5 times as long
as, and Full Auto writes no release of such a recording (a release hold on every route, also for
saved research and for a saved automatic approval) unless the fingerprint names it. Radio edits
(Journey "Journey From Eden", 44% shorter than the album take) and album versions somewhat longer
than a single edit are unchanged. Everything runs on the synthetic UAT seed; no provider is
contacted.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete, select

import beatneat.automation.service as service_module
from beatneat.application.deep_research_service import _with_edit_identity
from beatneat.application.release_policy import EDIT_IDENTITY_MARKER, FINGERPRINT_LEAD_SOURCE
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import (
    AutomationService,
    _full_auto_candidate_has_canonical_original_release,
    _full_auto_file_much_longer_than_recording,
    _FullAutoExpectedOutcome,
)
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.duration import MUCH_LONGER_FILE_RATIO, file_much_longer_than_recording
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.musicbrainz import MusicBrainzRecording

_NOW = datetime(2026, 10, 1, tzinfo=UTC)
_ALBUM_RECORDING = "53252a8d-5796-49bd-8613-f96aa479c4bf"
_LONG_RECORDING = "d9c69a11-c493-4702-99b7-ee7df2a32585"
_CANONICAL = (
    "Deep Research used filename, MusicBrainz indexed search, canonical recording data, "
    "local-versus-reference duration, and original-release chronology (original-album "
    "verification v18), canonical primary Album release context; exact original-era catalog "
    f"album track verified v1; {EDIT_IDENTITY_MARKER}. Human review remains required. "
    "precision-guards policy v1."
)
_FINGERPRINT_CONFIRMED = _CANONICAL.replace(
    "Deep Research used filename", f"Deep Research used {FINGERPRINT_LEAD_SOURCE}"
)


def _anomaly(local: float, expected: float) -> str:
    delta = local - expected
    direction = "longer" if delta > 0 else "shorter"
    return (
        f"Material duration anomaly: Local duration {local:.1f} s; expected {expected:.1f} s; "
        f"difference {delta:+.1f} s ({abs(delta) / expected:.1%} {direction}). A different edit, "
        "truncated file, or extended recording remains possible."
    )


# ---- the rule ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("local", "expected"),
    [
        (441.6, 191.5),  # #922 Lou Rawls "World of Trouble" for "Black and Blue"
        (415.4, 229.1),  # Gov't Mule "John the Revelator" for "Dose"
        (395.8, 241.0),  # Brian Auger "Happiness Is Just Around the Bend" for "Here and Now"
        (258.3, 157.9),  # Van Halen "You Really Got Me" with "Eruption" in front
        (1170.7, 290.0),  # a damaged file that decodes to four times the album track
    ],
)
def test_much_longer_files(local: float, expected: float) -> None:
    assert MUCH_LONGER_FILE_RATIO == 1.5
    assert file_much_longer_than_recording(local, expected)


@pytest.mark.parametrize(
    ("local", "expected"),
    [
        (300.0, 202.0),  # Madness "Our House": the 12" mix, x1.48
        (432.0, 323.0),  # The Silencers "Scottish Rain", x1.34
        (458.0, 358.0),  # +100 s is no bound on its own: x1.28
        (223.0, 194.0),  # The Clash "Rock the Casbah", the album version of a shorter take
        (190.0, 340.0),  # Journey "Journey From Eden": a radio edit 44% shorter
        (241.0, 241.0),
        (31.0, 20.0),  # x1.55, but 11 s is inside the 12 s tolerance
        (None, 191.5),
        (441.6, None),
    ],
)
def test_album_versions_edits_and_unknown_lengths_are_not(
    local: float | None, expected: float | None
) -> None:
    assert not file_much_longer_than_recording(local, expected)


# ---- research: the edit identity ---------------------------------------------------------------


def _recording(recording_id: str, ms: int) -> MusicBrainzRecording:
    return MusicBrainzRecording(recording_id, "World of Trouble", "Lou Rawls", ms, (), _NOW, False)


def _album_proposal(confidence: float = 0.624) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=_ALBUM_RECORDING,
        provider_release_id="fd63c7bd-5d36-45fe-9c23-cf27cd377e9e",
        title="World of Trouble",
        artist="Lou Rawls",
        album="Black and Blue",
        release_group_id="ec2501cb-d15b-4763-a394-17dbfe64f8a9",
        release_date="1963",
        original_release_date="1963",
        edition="US \N{MIDDLE DOT} Official",
        source_url=None,
        confidence_score=confidence,
        recording_confidence_score=confidence,
        release_confidence_score=0.49,
        rank=1,
        query_summary="Deep Research. Human review remains required.",
        retrieved_at=_NOW,
    )


def _edit_identity(seconds: float, album_ms: int, other_ms: int) -> CandidateProposal:
    inventory = SimpleNamespace(
        path=Path("M:/Blues/Lou Rawls - World Of Trouble-Copy(1).mp3"),
        artist="Lou Rawls",
        title="World Of Trouble",
        duration_seconds=seconds,
        fingerprint_duration_seconds=seconds,
    )
    proposable = [
        (_recording(_ALBUM_RECORDING, album_ms), None, None, 0.8, None, 0.624, ()),
        (_recording(_LONG_RECORDING, other_ms), None, None, 0.99, None, 0.99, ()),
    ]
    ((_score, _rank, proposal),) = _with_edit_identity(
        inventory,  # type: ignore[arg-type]
        [(0.624, 1, _album_proposal())],
        proposable,
    )
    return proposal


def test_lou_rawls_lends_no_identity_to_the_album_recording() -> None:
    proposal = _edit_identity(441.64, 191_467, 442_000)

    assert proposal.recording_confidence_score == 0.624  # below Full Auto's 0.80 identity gate
    assert EDIT_IDENTITY_MARKER not in proposal.query_summary
    assert proposal.album == "Black and Blue"


@pytest.mark.parametrize(
    ("seconds", "album_ms", "other_ms"),
    [
        # Journey "Journey From Eden": the radio edit, 44% shorter than the album take.
        (190.0, 340_000, 190_000),
        # The album version somewhat longer than the single take MusicBrainz files on the album.
        (258.0, 199_000, 258_000),
    ],
)
def test_edits_and_album_versions_keep_their_identity(
    seconds: float, album_ms: int, other_ms: int
) -> None:
    proposal = _edit_identity(seconds, album_ms, other_ms)

    assert proposal.recording_confidence_score == 0.99
    assert EDIT_IDENTITY_MARKER in proposal.query_summary


# ---- Full Auto on the synthetic seed ----------------------------------------------------------


def _seed(
    tmp_path: Path,
    name: str,
    *,
    local: float = 441.64,
    expected: float = 191.5,
    summary: str = _CANONICAL,
    tag_title: str = "World Of Trouble",
    composer: str | None = None,
) -> tuple[Path, AutomationService, str]:
    """#922's shape: saved research with the lent identity (0.99) and the anomaly evidence."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(
        update={"full_auto_moderate_evidence": "apply_confident_fields"}
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    renamed = seeded.source_path.with_name("Lou Rawls - World Of Trouble-Copy(1).mp3")
    seeded.source_path.rename(renamed)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.path = str(renamed)
        inventory.normalized_path = normalize_path(renamed)
        inventory.filename = renamed.name
        inventory.artist, inventory.title = "Lou Rawls", tag_title
        inventory.album = "The Legendary Lou Rawls"
        inventory.album_artist = "Lou Rawls"
        inventory.date = "1992-02-25"
        inventory.duration_seconds = local
        inventory.fingerprint_duration_seconds = local
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = _ALBUM_RECORDING
        candidate.provider_release_id = "fd63c7bd-5d36-45fe-9c23-cf27cd377e9e"
        candidate.release_group_id = "ec2501cb-d15b-4763-a394-17dbfe64f8a9"
        candidate.artist, candidate.title = "Lou Rawls", "World of Trouble"
        candidate.album = "Black and Blue"
        candidate.album_artist = None
        candidate.release_date = "1963"
        candidate.original_release_date = "1963"
        candidate.edition = "US \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.99
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.624
        candidate.composer = composer
        inventory.composer = None
        candidate.query_summary = summary
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.provider_lookup_state = "completed"
        inventory.current_identification_run_id = candidate.identification_run_id
        session.execute(
            delete(CandidateEvidenceModel).where(
                CandidateEvidenceModel.candidate_id == candidate.id,
                CandidateEvidenceModel.kind == "duration_integrity",
            )
        )
        session.add(
            CandidateEvidenceModel(
                candidate_id=candidate.id,
                source="MusicBrainz",
                kind="duration_integrity",
                supports=abs(local - expected) <= max(12.0, expected * 0.08),
                weight=0.0,
                summary=_anomaly(local, expected),
                source_url=f"https://musicbrainz.org/recording/{_ALBUM_RECORDING}",
                retrieved_at=_NOW,
            )
        )
        candidate_id = candidate.id
    return renamed, service, candidate_id


@pytest.fixture
def behind_the_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every length warning waits for the person before a route is chosen (0.9.10). What the
    routes do with such a file stays the second guard, for research that carries no warning."""

    monkeypatch.setattr(service_module, "_hold_warning", lambda _item: None)


def _select(path: Path, service: AutomationService) -> tuple[Any, bool, dict[str, Any] | None]:
    try:
        item, release_preserved = service._full_auto_review_selection(path)
        outcome = None if item is not None else service._full_auto_expected_outcome(path)
    finally:
        service.close()
    return item, release_preserved, outcome


@pytest.mark.parametrize("warned", [True, False])
def test_lou_rawls_is_held_for_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, warned: bool
) -> None:
    """#922: before 0.7.34 the full route wrote "Black and Blue" (1963)."""

    if not warned:
        monkeypatch.setattr(service_module, "_hold_warning", lambda _item: None)

    path, service, _candidate_id = _seed(tmp_path, "rawls")
    row = service._review_queue_item(path)
    assert row is not None and row.duration_kind == "extended"
    assert (row.duration_local_seconds, row.duration_expected_seconds) == (441.6, 191.5)

    try:
        with pytest.raises(_FullAutoExpectedOutcome) as held:
            service._full_auto_review_selection(path)
    finally:
        service.close()

    # Review's own warning. Behind it, with nothing else to write (the title's spelling is the
    # file's), the release hold.
    assert held.value.outcome == "manual_release_review"
    assert held.value.classification == (
        {"approval_warnings": [held.value.message]}
        if warned
        else {"reason": "file_much_longer_than_recording"}
    )
    assert "442 s" in str(held.value.message) and "192 s" in str(held.value.message)


@pytest.mark.parametrize(
    ("local", "expected", "composer", "summary"),
    [
        (441.64, 191.5, "Lou Rawls", _CANONICAL),  # with something confident to write
        (441.64, 191.5, None, _FINGERPRINT_CONFIRMED),
        (190.0, 340.0, None, _CANONICAL),  # a radio edit of the album take
        (258.0, 199.0, None, _CANONICAL),  # an album version, x1.30
    ],
)
def test_every_length_warning_waits_for_the_person(
    tmp_path: Path, local: float, expected: float, composer: str | None, summary: str
) -> None:
    path, service, _candidate_id = _seed(
        tmp_path, "waits", local=local, expected=expected, composer=composer, summary=summary
    )
    try:
        with pytest.raises(_FullAutoExpectedOutcome) as held:
            service._full_auto_review_selection(path)
    finally:
        service.close()
    assert held.value.outcome == "manual_release_review"
    assert held.value.requires_attention
    assert "Duration anomaly" in str(held.value.message)


@pytest.mark.usefixtures("behind_the_warning")
def test_the_identity_route_keeps_the_release(tmp_path: Path) -> None:
    """With something confident to write (here the song's composer) the identity route writes it."""

    path, service, _candidate_id = _seed(tmp_path, "rawls-identity", composer="Lou Rawls")

    item, release_preserved, outcome = _select(path, service)

    assert outcome is None
    assert item is not None and item.review_state == "approved"
    assert release_preserved
    assert item.proposed_composer == "Lou Rawls"
    # The file's own album and date stay (the approval locks them to the file's tags).
    assert item.proposed_album != "Black and Blue"
    assert item.proposed_date != "1963"


def test_the_shared_predicate_names_lou_rawls(tmp_path: Path) -> None:
    """The Review tier estimate asks the same function with the Review row and its candidate."""

    path, service, candidate_id = _seed(tmp_path, "rawls-predicate")
    try:
        row = service._review_queue_item(path)
        with service.session_factory() as session:
            dossier = IdentificationReviewRepository(session).get_dossier(candidate_id)
        assert row is not None and dossier is not None
        candidate = dossier.candidate
        assert _full_auto_file_much_longer_than_recording(row, candidate)
        # The canonical gate alone still passes; the length is the Review row's to tell.
        assert _full_auto_candidate_has_canonical_original_release(
            candidate,
            current_album=row.current_album,
            current_album_artist=row.current_album_artist,
            current_date=row.current_date,
        )
        # Another candidate than the row's top one is not judged by the row's length, nor is
        # a candidate whose recording the fingerprint names.
        assert not _full_auto_file_much_longer_than_recording(row, replace(candidate, id="other"))
        assert not _full_auto_file_much_longer_than_recording(
            row, replace(candidate, query_summary=_FINGERPRINT_CONFIRMED)
        )
        assert not _full_auto_file_much_longer_than_recording(None, candidate)
    finally:
        service.close()


@pytest.mark.usefixtures("behind_the_warning")
def test_the_fingerprint_lets_the_full_route_write(tmp_path: Path) -> None:
    path, service, _candidate_id = _seed(tmp_path, "rawls-fp", summary=_FINGERPRINT_CONFIRMED)

    item, release_preserved, _outcome = _select(path, service)

    assert item is not None and item.review_state == "approved"
    assert not release_preserved
    assert item.proposed_album == "Black and Blue"


@pytest.mark.parametrize(
    ("local", "expected"),
    [
        (190.0, 340.0),  # a radio edit of the album take
        (258.0, 199.0),  # an album version, x1.30
    ],
)
@pytest.mark.usefixtures("behind_the_warning")
def test_edits_and_album_versions_still_write_the_parent_album(
    tmp_path: Path, local: float, expected: float
) -> None:
    path, service, _candidate_id = _seed(tmp_path, "edit", local=local, expected=expected)

    item, release_preserved, _outcome = _select(path, service)

    assert item is not None and item.review_state == "approved"
    assert not release_preserved
    assert item.proposed_album == "Black and Blue"


@pytest.mark.usefixtures("behind_the_warning")
def test_a_saved_automatic_approval_keeps_the_release(tmp_path: Path) -> None:
    """An automatic approval made before 0.7.34 is replayed with the release kept."""

    path, service, candidate_id = _seed(tmp_path, "rawls-replay", composer="Lou Rawls")
    service.approve(path, candidate_id, decision_origin="full_auto")

    item, release_preserved, _outcome = _select(path, service)

    assert item is not None and item.review_state == "approved"
    assert release_preserved  # Full Auto writes the approval with the release fields kept
