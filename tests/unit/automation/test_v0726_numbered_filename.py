"""v0.7.26: a "NN Artist - Title" filename naming another act and song than the tags is held.

Example: "04 Jack Ely - Louie, Louie.mp3" (on "The Best of Jukebox Rock: 1963,
Vol. 3") carries The Drifters "Please Stay" tags copied from its sibling track 04. Research agreed
with the tags and the row went strong on the full route; its marker FP-DISAGREES says the file's
fingerprint names other recordings than the proposal. Neither filename rule fired: 0.7.9's needs
an explicit "Artist - Title" identity, which a bare track number withholds ("15 Summertime Girls -
Y&T" is Title - Artist, "14 Joey Dee - Peppermint Twist" Artist - Title), and 0.7.23's title-only
rule needs a name without "A - B". Now, when neither name of "NN A - B", in either position, is the
tags' act or song, only the fingerprint decides. Everything runs on the synthetic UAT seed and
never touches a provider.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.proposal_quality import (
    bare_numbered_filename_parts,
    explicit_filename_identity,
    filename_names_another_act_and_song,
    filename_title_hint,
)
from beatneat.application.release_policy import (
    FINGERPRINT_DISAGREES_MARKER,
    FINGERPRINT_LEAD_SOURCE,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path

_CANONICAL = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)
# #8: the tags led research, and the fingerprint names other recordings than the proposal's.
_FINGERPRINT_DISAGREES = _CANONICAL.replace(
    ". Human review", f"; {FINGERPRINT_DISAGREES_MARKER}. Human review"
).replace("Deep Research used", f"Deep Research used current tags, {FINGERPRINT_LEAD_SOURCE},")
# Research led by the file's own fingerprint, which names the proposed recording.
_FINGERPRINT_CONFIRMED = _CANONICAL.replace(
    "Deep Research used", f"Deep Research used {FINGERPRINT_LEAD_SOURCE},"
)
_DRIFTERS = "The Drifters"
_PLEASE_STAY = "Please Stay"


# ---- the rule --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "artist", "title", "conflict"),
    [
        # #8: neither "Jack Ely" nor "Louie, Louie" is the tags' act or song.
        ("04 Jack Ely - Louie, Louie.mp3", _DRIFTERS, _PLEASE_STAY, True),
        ("04 Jack Ely - Louie, Louie-Copy(1).mp3", _DRIFTERS, _PLEASE_STAY, True),
        ("04 Louie, Louie - Jack Ely.mp3", _DRIFTERS, _PLEASE_STAY, True),
        # The act or the song agrees, after normalization, in either position.
        ("04 Jack Ely - Louie, Louie.mp3", "Jack Ely", "Louie Louie", False),
        ("04 Jack Ely - Louie, Louie.mp3", "The Kingsmen", "Louie, Louie", False),
        ("04 Jack Ely - Louie, Louie.mp3", "Jack Ely", _PLEASE_STAY, False),
        ("03 Drifters - Please Stay (Mono).mp3", _DRIFTERS, _PLEASE_STAY, False),
        ("07 Kingsmen - Louie Louie.mp3", "The Kingsmen", "Louie, Louie", False),
        ("15 Summertime Girls - Y&T.mp3", "Y&T", "Summertime Girls", False),
        ("14 Joey Dee - Peppermint Twist.mp3", "Joey Dee & the Starliters", "Peppermint Twist",
         False),
        # A generic name spells neither an act nor a song.
        ("01 Track 01 - Unknown Artist.mp3", _DRIFTERS, _PLEASE_STAY, False),
        # Not the bare-number form: other rules decide these.
        ("04 - Louie, Louie.mp3", _DRIFTERS, _PLEASE_STAY, False),
        ("04 - Jack Ely - Louie, Louie.mp3", _DRIFTERS, _PLEASE_STAY, False),
        ("04. Jack Ely - Louie, Louie.mp3", _DRIFTERS, _PLEASE_STAY, False),
        ("Jack Ely - Louie, Louie.mp3", _DRIFTERS, _PLEASE_STAY, False),
        ("1998-011-Jack Ely-Louie, Louie.mp3", _DRIFTERS, _PLEASE_STAY, False),
        ("030(16) - Jack Ely - Louie, Louie.mp3", _DRIFTERS, _PLEASE_STAY, False),
        ("04 Jack Ely - Louie - Louie.mp3", _DRIFTERS, _PLEASE_STAY, False),
    ],
)  # fmt: skip
def test_a_numbered_artist_title_filename_naming_another_act_and_song(
    filename: str, artist: str, title: str, conflict: bool
) -> None:
    assert (
        filename_names_another_act_and_song(Path(filename), title=title, artist=artist) is conflict
    )


def test_why_the_older_rules_did_not_fire() -> None:
    """A bare track number withholds the explicit identity and the title hint (unchanged)."""

    path = Path("04 Jack Ely - Louie, Louie.mp3")
    assert explicit_filename_identity(path) is None
    assert filename_title_hint(path) is None
    assert bare_numbered_filename_parts(path) == ("Jack Ely", "Louie, Louie")
    # "04 " is a track number, never part of the act ("04 Jack Ely").
    assert bare_numbered_filename_parts(Path("04 - Louie, Louie.mp3")) is None
    assert bare_numbered_filename_parts(Path("030(16) - Jack Ely - Louie, Louie.mp3")) is None
    assert bare_numbered_filename_parts(Path("1998-011-Jack Ely-Louie, Louie.mp3")) is None


def test_missing_tags_are_no_conflict() -> None:
    path = Path("04 Jack Ely - Louie, Louie.mp3")
    assert not filename_names_another_act_and_song(path, title=None, artist=_DRIFTERS)
    assert not filename_names_another_act_and_song(path, title=_PLEASE_STAY, artist=None)


# ---- Full Auto on the synthetic seed ---------------------------------------------------------


def _seed(tmp_path: Path, name: str, filename: str, **changes: object) -> tuple[Any, Any]:
    """The seed's file renamed to ``filename``, tagged and proposed The Drifters "Please Stay"
    (the full route: a proven release), with ``changes`` applied."""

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
        inventory.title = _PLEASE_STAY
        inventory.artist = _DRIFTERS
        inventory.album = "... At Their Best"
        inventory.album_artist = _DRIFTERS
        inventory.date = "2000"
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.title = _PLEASE_STAY
        candidate.artist = _DRIFTERS
        candidate.album = "Save the Last Dance for Me"
        candidate.release_date = "1962"
        candidate.original_release_date = "1962"
        candidate.edition = "US \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.96
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.96
        candidate.composer = None
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.provider_lookup_state = "completed"
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
    return renamed, service


def _select(path: Path, service: Any) -> tuple[Any, dict[str, Any] | None]:
    """Full Auto's selection and, for a declined track, the outcome it reports."""

    try:
        item, _release_preserved = service._full_auto_review_selection(path)
        outcome = None if item is not None else service._full_auto_expected_outcome(path)
    finally:
        service.close()
    return item, outcome


def test_tags_copied_from_a_sibling_track_are_held(tmp_path: Path) -> None:
    """#8: the filename names Jack Ely's "Louie, Louie"; the tags and the proposal The Drifters'
    "Please Stay"; the fingerprint names other recordings."""

    path, service = _seed(
        tmp_path,
        "jack-ely",
        "04 Jack Ely - Louie, Louie.mp3",
        candidate__query_summary=_FINGERPRINT_DISAGREES,
    )

    item, outcome = _select(path, service)

    assert item is None  # left for Review, nothing approved
    assert outcome is not None
    assert outcome["outcome"] == "manual_release_review"
    assert outcome["classification"] == {"reason": "filename_names_another_act_and_song"}


def test_without_fingerprint_evidence_the_row_is_held_too(tmp_path: Path) -> None:
    path, service = _seed(tmp_path, "jack-ely-plain", "04 Jack Ely - Louie, Louie.mp3")

    item, outcome = _select(path, service)

    assert item is None
    assert outcome is not None
    assert outcome["classification"] == {"reason": "filename_names_another_act_and_song"}


def test_the_fingerprint_decides(tmp_path: Path) -> None:
    """Same rule as 0.7.9: a proposal the file's own fingerprint names is the audio."""

    path, service = _seed(
        tmp_path,
        "jack-ely-fingerprint",
        "04 Jack Ely - Louie, Louie.mp3",
        candidate__query_summary=_FINGERPRINT_CONFIRMED,
    )

    item, _outcome = _select(path, service)

    assert item is not None and item.review_state == "approved"


@pytest.mark.parametrize(
    "filename",
    [
        # The filename names the tags' act or song, in either position.
        "03 The Drifters - Please Stay.mp3",
        "03 Please Stay - The Drifters.mp3",
        "03 Drifters - Please Stay (Mono).mp3",
        # Chart-style prefixes stay as they were: no identity is read from them.
        "030(16) - The Drifters - Please Stay.mp3",
        "1962-044-The Drifters-Please Stay.mp3",
    ],
)
def test_agreeing_and_chart_style_filenames_still_pass(tmp_path: Path, filename: str) -> None:
    path, service = _seed(tmp_path, "agrees", filename)

    item, _outcome = _select(path, service)

    assert item is not None and item.review_state == "approved"
    assert item.proposed_album == "Save the Last Dance for Me"


def test_a_numbered_filename_naming_another_act_for_the_song_is_held(tmp_path: Path) -> None:
    """0.7.77 (``full_auto_identity_mismatch=review``): a "NN A - B" filename
    that names the proposal's song and another act ("08 The Clovers - Love Potion Number
    Nine.mp3" tagged and researched as Jewel Akens) is an identity conflict only the fingerprint
    settles; before 0.7.77 it passed, as it does under ``write_confident_fields``."""

    path, service = _seed(tmp_path, "other-act", "03 Jack Ely - Please Stay.mp3")
    try:
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
            service._full_auto_review_selection(path)
    finally:
        service.close()
    assert held.value.classification == {
        "reason": "proposal_names_another_act",
        "identity_conflict": "filename_artist",
    }

    path, service = _seed(tmp_path, "other-act-written", "03 Jack Ely - Please Stay.mp3")
    settings = service._settings().model_copy(
        update={"full_auto_identity_mismatch": "write_confident_fields"}
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    item, _outcome = _select(path, service)
    assert item is not None and item.review_state == "approved"


def test_a_numbered_title_only_filename_keeps_the_0723_rule(tmp_path: Path) -> None:
    """ "NN - Title" is 0.7.23's title-only filename; it names another song than the tags."""

    path, service = _seed(tmp_path, "title-only", "04 - Louie, Louie.mp3")

    item, outcome = _select(path, service)

    assert item is None
    assert outcome is not None
    assert outcome["classification"] == {"reason": "filename_title_names_another_song"}


def test_an_explicit_artist_title_filename_keeps_the_079_gate(tmp_path: Path) -> None:
    """ "NN - Artist - Title" is an explicit identity: the proposal disagrees with it."""

    path, service = _seed(tmp_path, "explicit", "04 - Jack Ely - Louie, Louie.mp3")

    item, outcome = _select(path, service)

    assert item is None
    assert outcome is not None
    assert outcome["classification"] == {"reason": "filename_identity_disagrees"}
