"""v0.7.20 Full Auto medley guard from a proposal review (Graham Nash "Chicago ...").

A box-set medley, "Chicago We Can Change The World" (241 s), was proposed as the album's 171 s
"Chicago". When the filename spells only the proposed title, the 0.7.19 title rule took it as
proof of a correction and the title lost its second song. Runs on the synthetic UAT seed; the
medley's second segment is short ("/ Coda") so the current identity still agrees and the
evidence route, which decides the title lock, is reached.

0.7.33: a title that names another segment differs from the proposal's by words, so only a
confirming fingerprint lets Full Auto write anything (``tags_title_names_another_song``); the
medley rule below is exercised with one.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0719_quality_guards import _seed, _select

import beatneat.automation.service as automation_module
from beatneat.application.release_policy import FINGERPRINT_LEAD_SOURCE
from beatneat.audio.media import inspect_media
from beatneat.db.models import CandidateEvidenceModel, IdentificationCandidateModel

_FINGERPRINT_CONFIRMED = (
    f"Deep Research used {FINGERPRINT_LEAD_SOURCE}, canonical recording data and "
    "original-release chronology (original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)


def _with_duration_evidence(service: automation_module.AutomationService, summary: str) -> None:
    with service.session_factory.begin() as session:
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert candidate is not None
        session.add(
            CandidateEvidenceModel(
                candidate_id=candidate.id,
                source="MusicBrainz",
                kind="duration_integrity",
                supports=False,
                weight=0.4,
                summary=summary,
                source_url=None,
                retrieved_at=datetime(2026, 9, 29, tzinfo=UTC),
            )
        )


@pytest.mark.parametrize("longer", [True, False], ids=["longer-medley", "same-length-medley"])
def test_full_auto_keeps_a_medley_title_the_filename_would_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, longer: bool
) -> None:
    # The filename spells the proposed title, which 0.7.19 read as a correction.
    monkeypatch.setattr(
        automation_module, "filename_title_hint", lambda _path: "Synthetic Verified Title"
    )
    seeded, service = _seed(
        tmp_path,
        "medley",
        inventory__title="Synthetic Verified Title / Coda",
        inventory__duration_seconds=241.0,
        inventory__fingerprint_duration_seconds=241.0,
        candidate__query_summary=_FINGERPRINT_CONFIRMED,
    )
    _with_duration_evidence(
        service,
        "Material duration anomaly: Local duration 241.0 s; expected 171.0 s; difference "
        "+70.0 s (40.9% longer). A different edit, truncated file, or extended recording "
        "remains possible."
        if longer
        else "No material anomaly: Local duration 241.0 s; expected 240.0 s; difference +1.0 s "
        "is within the 19.2 s tolerance.",
    )
    if longer:
        # 0.9.10: a song with a warning in Review waits for the person.
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
            _select(seeded, service)
        assert held.value.requires_attention and "(medley)" in held.value.message
        return

    # 0.8.37 (part AC2, limitation ID-24): a medley written with a slash keeps its title
    # with or without length evidence (before 0.8.37 a same-length file was written).
    item, release_preserved, locked = _select(seeded, service)

    assert item is not None and release_preserved is False
    assert item.proposed_album == "Canonical Original Album"
    assert locked == ["title"]
    assert item.proposed_title == inspect_media(seeded.source_path).metadata.title


def test_without_the_fingerprint_a_medley_title_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.7.33: the medley's title differs from the proposal's by words ("Coda")."""

    monkeypatch.setattr(
        automation_module, "filename_title_hint", lambda _path: "Synthetic Verified Title"
    )
    seeded, service = _seed(
        tmp_path,
        "medley-unconfirmed",
        inventory__title="Synthetic Verified Title / Coda",
        inventory__duration_seconds=241.0,
        inventory__fingerprint_duration_seconds=241.0,
    )

    try:
        item, _release_preserved = service._full_auto_review_selection(seeded.source_path)
        outcome = service._full_auto_expected_outcome(seeded.source_path)
    finally:
        service.close()

    assert item is None
    assert outcome is not None
    assert outcome["classification"] == {"reason": "tags_title_names_another_song"}


def test_review_queue_list_reports_the_duration_fields(tmp_path: Path) -> None:
    """The shared ``review.queue.list`` operation (HTTP, MCP and CLI) carries the new fields."""

    seeded, service = _seed(
        tmp_path,
        "queue",
        inventory__duration_seconds=377.0,
        inventory__fingerprint_duration_seconds=377.0,
    )
    _with_duration_evidence(
        service,
        "Material duration anomaly: Local duration 377.0 s; expected 259.0 s; difference "
        "+118.0 s (45.6% longer). A different edit, truncated file, or extended recording "
        "remains possible.",
    )
    try:
        document = service.invoke("review.queue.list", {"limit": 10})
    finally:
        service.close()

    item = document["items"][0]
    assert item["path"] == str(seeded.source_path)
    assert {
        key: item[key]
        for key in item
        if key.startswith("duration_") and key != "duration_integrity"
    } == {
        "duration_local_seconds": 377.0,
        "duration_expected_seconds": 259.0,
        "duration_delta_percent": 45.6,
        "duration_kind": "extended",
        "duration_header_seconds": None,
        # 0.8.25 (part W): the reason's duration sentence on its own, for the Why area.
        "duration_phrase": "Duration anomaly (extended): local 377 s vs expected 259 s (+46%).",
    }
    assert item["reason"].endswith(
        "Duration anomaly (extended): local 377 s vs expected 259 s (+46%)."
    )
