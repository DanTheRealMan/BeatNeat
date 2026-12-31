"""v0.7.23 Full Auto identity gates from a proposal review.

#660 "05 Cowboy Up.mp3" carried track 01's tags (Toby Keith "Should've Been a Cowboy"); research
agreed with the tags and the row went strong because the filename names no artist. #702 "Placebo -
Where is My Mind.MP3" is tagged Pixies on a Pixies best-of; research proposed Placebo's cover,
which the fingerprint does not name, and the identity route wrote only the artist. Everything runs
on the synthetic UAT seed and never touches a provider.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.proposal_quality import (
    FILENAME_TAG_TITLE_CONFLICT_THRESHOLD,
    filename_title_names_another_song,
)
from beatneat.application.release_policy import (
    FINGERPRINT_DISAGREES_MARKER,
    FINGERPRINT_LEAD_SOURCE,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path

# Proven release (the v0.7.19 fixtures' canonical proposal).
_CANONICAL = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)
# Research led by the file's own fingerprint, which names the proposed recording.
_FINGERPRINT_CONFIRMED = _CANONICAL.replace(
    "Deep Research used", f"Deep Research used {FINGERPRINT_LEAD_SOURCE},"
)
# No release proof, and the fingerprint names other recordings than the proposal's.
_FINGERPRINT_DISAGREES = (
    "Deep Research used current tags and canonical recording data (original-album verification "
    f"v18; precision-guards policy v1); {FINGERPRINT_DISAGREES_MARKER}. "
    "Human review remains required."
)


def _seed(tmp_path: Path, name: str, filename: str, **changes: object) -> tuple[Any, Any]:
    """The seed's file renamed to ``filename``, with its tags and proposal set by ``changes``."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(
        update={"full_auto_moderate_evidence": "apply_confident_fields"}
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    renamed = seeded.source_path.with_name(filename)
    seeded.source_path.rename(renamed)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.path = str(renamed)
        inventory.normalized_path = normalize_path(renamed)
        inventory.filename = renamed.name
        inventory.album = "Synthetic Source Album"
        inventory.date = "2003"
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.artist = inventory.artist
        candidate.album = "Canonical Original Album"
        candidate.release_date = "1977-10-01"
        candidate.original_release_date = "1977-10-01"
        candidate.edition = "US · Official"
        candidate.recording_confidence_score = 0.98
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.98
        candidate.composer = None
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
    return renamed, service


def _select(path: Path, service: Any) -> tuple[Any, bool]:
    try:
        item, release_preserved = service._full_auto_review_selection(path)
    finally:
        service.close()
    return item, bool(release_preserved)


# ---- the rule --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename_title", "tag_title", "conflict"),
    [
        ("Cowboy Up", "Should've Been a Cowboy", True),  # #660
        ("Synthetic Source", "88 Lines About 44 Women", True),
        # The filename names the tags' song.
        ("Should've Been A Cowboy", "Should've Been a Cowboy", False),
        ("Shouldve Been a Cowboy", "Should've Been a Cowboy", False),
        # Medley and segment filenames, subtitles, the act's name without a separator.
        ("Medley Aquarius Let the Sunshine In", "Aquarius / Let the Sunshine In", False),
        ("Chicago We Can Change The World", "Chicago", False),
        ("Toby Keith Should've Been A Cowboy", "Should've Been a Cowboy", False),
        # Bracketed and braced extras.
        ("Title {From X}", "Title", False),
        ("Title [Ballroom Version]", "Title", False),
        ("Some Title", "Some Title (Live)", False),
        # Generic names and no name.
        ("Track 05", "Should've Been a Cowboy", False),
        ("AudioTrack 01", "Should've Been a Cowboy", False),
        ("05", "Should've Been a Cowboy", False),
        (None, "Should've Been a Cowboy", False),
    ],
)
def test_a_title_only_filename_naming_another_song(
    filename_title: str | None, tag_title: str, conflict: bool
) -> None:
    assert FILENAME_TAG_TITLE_CONFLICT_THRESHOLD == 0.60
    assert filename_title_names_another_song(filename_title, tag_title) is conflict


# ---- #660: a title-only filename that names another song than the tags -------------------------


def test_tags_copied_from_another_track_are_held(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "cowboy-up",
        "05 Cowboy Up.mp3",
        inventory__title="Should've Been a Cowboy",
        candidate__title="Should've Been a Cowboy",
    )

    item, _release_preserved = _select(path, service)

    assert item is None  # left for Review, nothing approved


def test_a_filename_naming_the_tags_song_passes(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "cowboy-control",
        "01 Should've Been A Cowboy.mp3",
        inventory__title="Should've Been a Cowboy",
        candidate__title="Should've Been a Cowboy",
    )

    item, release_preserved = _select(path, service)

    assert item is not None and item.review_state == "approved"
    assert release_preserved is False
    assert item.proposed_album == "Canonical Original Album"


def test_the_fingerprint_decides_for_a_title_only_filename(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "cowboy-fingerprint",
        "05 Cowboy Up.mp3",
        inventory__title="Should've Been a Cowboy",
        candidate__title="Should've Been a Cowboy",
        candidate__query_summary=_FINGERPRINT_CONFIRMED,
    )

    item, _release_preserved = _select(path, service)

    assert item is not None and item.review_state == "approved"


@pytest.mark.parametrize(
    "filename",
    [
        "07 Medley Aquarius Let the Sunshine In.mp3",
        "07 Aquarius Let the Sunshine In {From Hair}.mp3",
        "07 Aquarius Let the Sunshine In [Ballroom Version].mp3",
    ],
)
def test_medley_and_bracketed_filenames_still_pass(tmp_path: Path, filename: str) -> None:
    path, service = _seed(
        tmp_path,
        "medley",
        filename,
        inventory__title="Aquarius / Let the Sunshine In",
        candidate__title="Aquarius / Let the Sunshine In",
    )

    item, _release_preserved = _select(path, service)

    assert item is not None and item.review_state == "approved"


def test_an_artist_title_filename_keeps_the_0_7_9_rule(tmp_path: Path) -> None:
    """The filename agrees with the proposal, but the tag names a different song."""

    from beatneat.application.review_warnings import TITLE_WARNING

    path, service = _seed(
        tmp_path,
        "gabrielle",
        "Gabrielle - Dreams.mp3",
        inventory__title="U.N.I.T.Y.",
        inventory__artist="Queen Latifah",
        candidate__title="Dreams",
        candidate__artist="Gabrielle",
    )

    with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
        _select(path, service)

    assert held.value.outcome == "manual_release_review"
    assert held.value.classification == {"approval_warnings": [TITLE_WARNING]}


# ---- #702: the identity route re-credits another act the fingerprint does not confirm ----------


def _placebo(tmp_path: Path, name: str, **changes: object) -> tuple[Path, Any]:
    values: dict[str, object] = {
        "inventory__title": "Where Is My Mind?",
        "inventory__artist": "Pixies",
        "inventory__album": "Wave of Mutilation: Best of Pixies",
        "candidate__title": "Where Is My Mind?",
        "candidate__artist": "Placebo",
        "candidate__album": "Covers",
        # No release proof: the identity route decides.
        "candidate__release_confidence_score": 0.30,
        "candidate__query_summary": _FINGERPRINT_DISAGREES,
    }
    values.update(changes)
    return _seed(tmp_path, name, "Placebo - Where is My Mind.MP3", **values)


def test_another_act_the_fingerprint_does_not_confirm_is_held(tmp_path: Path) -> None:
    """0.7.28: the filename names Placebo and the tags Pixies, so the row is held before the
    identity route (``filename_names_another_act_than_tags``); a tag credit that rule leaves
    alone but 0.7.23 counts as another act is still held as a re-credit."""

    path, service = _placebo(tmp_path, "placebo")
    item, _release_preserved = _select(path, service)
    assert item is None  # left for Review, nothing approved

    path, service = _placebo(
        tmp_path,
        "placebo-backstop",
        # The filename's act inside the tag credit: not another act to the 0.7.28 rule.
        inventory__artist="Placebo Pixies",
    )
    with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
        _select(path, service)

    assert held.value.outcome == "manual_release_review"
    assert held.value.classification == {"reason": "artist_recredit_fingerprint_disagrees"}


def test_without_a_disagreeing_fingerprint_the_identity_route_writes_the_artist(
    tmp_path: Path,
) -> None:
    """0.7.28: the file's fingerprint names the proposal's recording (without it, the filename
    and the tags naming different acts leave the row to Review)."""

    path, service = _placebo(
        tmp_path,
        "placebo-control",
        candidate__query_summary=_FINGERPRINT_DISAGREES.replace(
            f"; {FINGERPRINT_DISAGREES_MARKER}", ""
        ).replace("Deep Research used", f"Deep Research used {FINGERPRINT_LEAD_SOURCE},"),
    )

    item, release_preserved = _select(path, service)

    assert item is not None and item.review_state == "approved"
    assert release_preserved is True  # album and date kept
    assert item.proposed_artist == "Placebo"
    assert item.proposed_album != "Covers"  # the file's own album is kept


@pytest.mark.parametrize(
    ("current", "proposed", "another_act"),
    [
        ("Pixies", "Placebo", True),
        ("Placebo feat. Someone", "Placebo", False),  # a featured guest
        ("Placebo", "Placebo & His Orchestra", False),  # accompaniment
        ("The Pixies", "Pixies", False),  # a restyle
        ("Pixies", "Pixies & Kim Deal", False),  # a duet keeps the act
        ("Various Artists", "Placebo", False),  # a generic credit is filled in
        ("TAFKAP", "Prince", False),  # a MusicBrainz alias (stubbed alias graph)
        ("The Revolution", "Prince", True),
    ],
)
def test_another_act_ignores_restyles_guests_and_aliases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    current: str,
    proposed: str,
    another_act: bool,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-acts")
    service = AutomationService.open(seeded.app_paths)
    monkeypatch.setattr(
        automation_module.IdentificationWorkRepository,
        "provider_artist_aliases_for_name",
        lambda _self, *, provider, alias: (
            ("TAFKAP", "The Artist Formerly Known as Prince") if alias == "Prince" else ()
        ),
    )
    try:
        assert service._full_auto_credits_another_act(current, proposed) is another_act
    finally:
        service.close()
