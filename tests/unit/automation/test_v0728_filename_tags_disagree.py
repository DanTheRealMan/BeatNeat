"""v0.7.28 Full Auto: an agreeing "Artist - Title" filename does not outvote the tags' act.

Examples (reviewed by hand and held; Full Auto would have written them on the full route,
renaming the file): "Dan Hill - Lose Control.mp3" in "Billboard Top 100 of 2005" tagged Missy
Elliott Feat. Ciara & Fatman Scoop (research searched the filename and proposed Dan Hill's 1987
"Lose Control"), "Lisa Loeb - I Do.mp3" in a 2001 chart folder tagged Toya, "Sting - if I Ever
Lose My Faith in You.mp3" tagged Chris Botti (*In Boston*, 2009), and "Michael Jackson - Heal the
World.mp3" tagged USA For Africa "We Are The World" (+9.3 % against *Heal the World*). Everything
runs on the synthetic UAT seed and never touches a provider.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.release_policy import (
    FINGERPRINT_DISAGREES_MARKER,
    FINGERPRINT_LEAD_SOURCE,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import normalize_path

# Proven release: the full route writes every field when nothing holds the row.
_CANONICAL = (
    "Deep Research used filename, MusicBrainz indexed search, canonical recording data and "
    "original-release chronology (original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)
_FINGERPRINT_CONFIRMED = _CANONICAL.replace(
    "Deep Research used", f"Deep Research used {FINGERPRINT_LEAD_SOURCE},"
)
_FINGERPRINT_DISAGREES = _CANONICAL.replace(
    ". Human review", f"; {FINGERPRINT_DISAGREES_MARKER}. Human review"
)
_MISSY = "Missy Elliott Feat\u2024 Ciara & Fatman Scoop"


def _seed(
    tmp_path: Path,
    name: str,
    filename: str,
    *,
    tags: tuple[str | None, str | None],
    proposal: tuple[str, str],
    duration_summary: str | None = None,
    **changes: object,
) -> tuple[Path, AutomationService]:
    """The seed's file as ``filename``, tagged ``tags`` (artist, title), proposed ``proposal``."""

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
        inventory.artist, inventory.title = tags
        inventory.album = "The Cookbook"
        inventory.album_artist = None
        inventory.date = "2005"
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.artist, candidate.title = proposal
        candidate.album = "Canonical Original Album"
        candidate.release_date = "1987-08-11"
        candidate.original_release_date = "1987-08-11"
        candidate.edition = "US \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.99
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.99
        candidate.composer = None
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.provider_lookup_state = "completed"
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
        if duration_summary is not None:
            session.add(
                CandidateEvidenceModel(
                    candidate_id=candidate.id,
                    source="MusicBrainz",
                    kind="duration_integrity",
                    supports=duration_summary.startswith("No material"),
                    weight=0.4,
                    summary=duration_summary,
                    source_url=None,
                    retrieved_at=datetime(2026, 9, 30, tzinfo=UTC),
                )
            )
    return renamed, service


def _select(path: Path, service: AutomationService) -> tuple[Any, dict[str, Any] | None]:
    """Full Auto's selection and, for a declined track, the outcome it reports."""

    try:
        item, _release_preserved = service._full_auto_review_selection(path)
        outcome = None if item is not None else service._full_auto_expected_outcome(path)
    finally:
        service.close()
    return item, outcome


# ---- Task A: the tags name another act -----------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "tags", "proposal"),
    [
        ("Dan Hill - Lose Control.mp3", (_MISSY, "Lose Control"), ("Dan Hill", "Lose Control")),
        ("Lisa Loeb - I Do.mp3", ("Toya", "I Do"), ("Lisa Loeb", "I Do")),
        (
            "Sting - if I Ever Lose My Faith in You.mp3",
            ("Chris Botti", "If I Ever Lose My Faith In You"),
            ("Sting", "If I Ever Lose My Faith in You"),
        ),
    ],
    ids=["dan-hill", "lisa-loeb", "sting-chris-botti"],
)
def test_tags_naming_another_act_hold_the_row(
    tmp_path: Path, filename: str, tags: tuple[str, str], proposal: tuple[str, str]
) -> None:
    path, service = _seed(tmp_path, "another-act", filename, tags=tags, proposal=proposal)

    item, outcome = _select(path, service)

    assert item is None  # left for Review: nothing approved, nothing renamed
    assert outcome is not None
    assert outcome["outcome"] == "manual_release_review"
    assert outcome["classification"] == {"reason": "filename_names_another_act_than_tags"}
    assert f'"{proposal[0]}"' in outcome["message"] and f'"{tags[0]}"' in outcome["message"]


def test_a_disagreeing_fingerprint_does_not_release_the_hold(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "fingerprint-disagrees",
        "Dan Hill - Lose Control.mp3",
        tags=(_MISSY, "Lose Control"),
        proposal=("Dan Hill", "Lose Control"),
        candidate__query_summary=_FINGERPRINT_DISAGREES,
    )

    item, outcome = _select(path, service)

    assert item is None
    assert outcome is not None
    assert outcome["classification"] == {"reason": "filename_names_another_act_than_tags"}


def test_the_fingerprint_decides(tmp_path: Path) -> None:
    """Same principle as 0.7.9: a proposal the file's own fingerprint names is the audio."""

    path, service = _seed(
        tmp_path,
        "fingerprint",
        "Dan Hill - Lose Control.mp3",
        tags=(_MISSY, "Lose Control"),
        proposal=("Dan Hill", "Lose Control"),
        candidate__query_summary=_FINGERPRINT_CONFIRMED,
    )

    item, _outcome = _select(path, service)

    assert item is not None and item.review_state == "approved"


@pytest.mark.parametrize(
    ("filename", "tags", "proposal"),
    [
        # The tags agree with the proposal.
        ("Dan Hill - Lose Control.mp3", ("Dan Hill", "Lose Control"), ("Dan Hill", "Lose Control")),
        # Blank or unknown tags name no act.
        ("Dan Hill - Lose Control.mp3", (None, "Lose Control"), ("Dan Hill", "Lose Control")),
        (
            "Dan Hill - Lose Control.mp3",
            ("Various Artists", "Lose Control"),
            ("Dan Hill", "Lose Control"),
        ),
        (
            "Dan Hill - Lose Control.mp3",
            ("Unknown Artist", "Lose Control"),
            ("Dan Hill", "Lose Control"),
        ),
        # Credit style only: a featured guest, "&"/"and", "The", look-alike punctuation, accents.
        (
            "Missy Elliott - Lose Control.mp3",
            (_MISSY, "Lose Control"),
            ("Missy Elliott", "Lose Control"),
        ),
        (
            "Simon and Garfunkel - The Boxer.mp3",
            ("Simon & Garfunkel", "The Boxer"),
            ("Simon and Garfunkel", "The Boxer"),
        ),
        ("Beatles - Help!.mp3", ("The Beatles", "Help!"), ("The Beatles", "Help!")),
        (
            "Mr. Cheeks - Lights, Camera, Action!.mp3",
            ("Mr\u2024 Cheeks", "Lights, Camera, Action!"),
            ("Mr. Cheeks", "Lights, Camera, Action!"),
        ),
        (
            "Beyonce - Halo.mp3",
            ("Beyonc\u00e9", "Halo"),
            ("Beyonc\u00e9", "Halo"),
        ),
        (
            "Jimi Hendrix - Purple Haze.mp3",
            ("The Jimi Hendrix Experience", "Purple Haze"),
            ("Jimi Hendrix", "Purple Haze"),
        ),
    ],
    ids=[
        "tags-agree",
        "blank-artist",
        "various-artists",
        "unknown-artist",
        "featured-guest",
        "ampersand",
        "leading-the",
        "look-alike-dot",
        "diacritics",
        "words-inside",
    ],
)
def test_agreeing_blank_and_restyled_tags_still_pass(
    tmp_path: Path, filename: str, tags: tuple[str | None, str], proposal: tuple[str, str]
) -> None:
    path, service = _seed(tmp_path, "passes", filename, tags=tags, proposal=proposal)

    item, _outcome = _select(path, service)

    assert item is not None and item.review_state == "approved"
    assert item.proposed_album == "Canonical Original Album"


def test_a_musicbrainz_alias_of_the_act_is_the_same_act(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ "John Cougar" names John Mellencamp: the provider alias graph says so."""

    monkeypatch.setattr(
        automation_module.IdentificationWorkRepository,
        "provider_artist_aliases_for_name",
        lambda _self, *, provider, alias: (
            ("John Cougar", "John Cougar Mellencamp") if alias == "John Mellencamp" else ()
        ),
    )
    path, service = _seed(
        tmp_path,
        "alias",
        "John Mellencamp - Hurts So Good.mp3",
        tags=("John Cougar", "Hurts So Good"),
        proposal=("John Mellencamp", "Hurts So Good"),
    )

    item, _outcome = _select(path, service)

    assert item is not None and item.review_state == "approved"


# ---- Task B: another song that shares words ------------------------------------------------------

_HEAL_THE_WORLD = "Michael Jackson - Heal the World.mp3"
_EXTENDED = (
    "Material duration anomaly: Local duration 419.7 s; expected 384.0 s; difference +35.7 s "
    "(9.3% longer). A different edit, truncated file, or extended recording remains possible."
)


@pytest.mark.parametrize("tag_artist", ["USA For Africa", "Michael Jackson"])
def test_a_title_sharing_words_with_the_proposal_is_another_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tag_artist: str
) -> None:
    """ "We Are The World" / "Heal the World" scored 0.80 lenient similarity; the song rule is
    reported before the act rule."""

    # The length's own warning in Review waits for the person first; this is the guard behind it.
    monkeypatch.setattr(automation_module, "_hold_warning", lambda _item: None)
    path, service = _seed(
        tmp_path,
        "heal-the-world",
        _HEAL_THE_WORLD,
        tags=(tag_artist, "We Are The World"),
        proposal=("Michael Jackson", "Heal the World"),
        duration_summary=_EXTENDED,
    )

    item, outcome = _select(path, service)

    assert item is None
    assert outcome is not None
    assert outcome["classification"] == {"reason": "filename_tags_name_different_songs"}
    assert "We Are The World" in outcome["message"]
    assert "length" not in outcome["message"]  # the words decided, not the length


@pytest.mark.parametrize(
    ("duration_summary", "held"),
    [
        (_EXTENDED, True),
        (
            "No material anomaly: Local duration 384.5 s; expected 384.0 s; difference +0.5 s is "
            "within the 30.7 s tolerance.",
            False,
        ),
        (None, False),
    ],
    ids=["extended-held", "same-length-0733-held", "no-evidence-0733-held"],
)
def test_the_length_breaks_a_tie_between_titles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, duration_summary: str | None, held: bool
) -> None:
    """ "Blacksnake Blues" / "Black Snake Slide" is not plainly another song (spacing), nor
    plainly the same; a local length that fits the proposal badly decides.

    0.7.33: "Blues" / "Slide" is a word the titles differ by (``title_words_differ``), so with a
    fitting length, or none known, the fingerprint decides too (test_v0733_title_words.py).
    """

    # The length's own warning in Review waits for the person first; this is the guard behind it.
    monkeypatch.setattr(automation_module, "_hold_warning", lambda _item: None)
    path, service = _seed(
        tmp_path,
        "tie",
        "Elmore James - Black Snake Slide.mp3",
        tags=("Elmore James", "Blacksnake Blues"),
        proposal=("Elmore James", "Black Snake Slide"),
        duration_summary=duration_summary,
    )

    item, outcome = _select(path, service)

    if held:
        assert item is None
        assert outcome is not None
        assert outcome["classification"] == {"reason": "filename_tags_name_different_songs"}
        assert "the file's length also fits the proposal badly" in outcome["message"]
    else:
        assert item is None
        assert outcome is not None
        assert outcome["classification"] == {"reason": "tags_title_names_another_song"}


def test_a_versioned_tag_title_with_another_length_is_not_another_song() -> None:
    """ "Soulshine (radio edit)" is the proposal's song in another version: the version rules
    decide it (a source-version hold here), not the filename-and-tags rule."""

    candidate = SimpleNamespace(
        title="Soulshine",
        artist="Gov't Mule",
        provider="musicbrainz-deep-research",
        query_summary=_CANONICAL,
    )
    for duration_kind in (None, "edit", "extended", "medley"):
        assert (
            automation_module._full_auto_filename_tags_decline(
                Path("Gov't Mule - Soulshine.mp3"),
                tag_title="Soulshine (radio edit)",
                tag_artist="Gov't Mule",
                candidate=candidate,
                duration_kind=duration_kind,
            )
            is None
        )


# ---- one function for Full Auto and the Review tier estimate -------------------------------------


def test_the_tier_estimate_asks_the_same_function() -> None:
    """``_full_auto_filename_tags_decline`` is what the evidence path runs; without the provider
    alias graph (``credits_another_act``) it is the pure rule."""

    decline = automation_module._full_auto_filename_tags_decline
    candidate = SimpleNamespace(
        title="Lose Control",
        artist="Dan Hill",
        provider="musicbrainz-deep-research",
        query_summary=_CANONICAL,
    )
    path = Path("M:/Billboard Top 100 of 2005/Dan Hill - Lose Control.mp3")

    reason = decline(path, tag_title="Lose Control", tag_artist=_MISSY, candidate=candidate)
    assert reason is not None and reason[0] == "filename_names_another_act_than_tags"
    assert (
        decline(
            path,
            tag_title="Lose Control",
            tag_artist=_MISSY,
            candidate=candidate,
            credits_another_act=lambda _current, _proposed: False,
        )
        is None
    )
    assert (
        decline(path, tag_title="Lose Control", tag_artist="Dan Hill", candidate=candidate) is None
    )
    confirmed = SimpleNamespace(**{**vars(candidate), "query_summary": _FINGERPRINT_CONFIRMED})
    assert decline(path, tag_title="Lose Control", tag_artist=_MISSY, candidate=confirmed) is None
    heal = SimpleNamespace(
        **{**vars(candidate), "title": "Heal the World", "artist": "Michael Jackson"}
    )
    reason = decline(
        Path(_HEAL_THE_WORLD),
        tag_title="We Are The World",
        tag_artist="USA For Africa",
        candidate=heal,
    )
    assert reason is not None and reason[0] == "filename_tags_name_different_songs"
    # The earlier rules keep their reasons (0.7.23, 0.7.26).
    cowboy = SimpleNamespace(**{**vars(candidate), "title": "Should've Been a Cowboy"})
    reason = decline(
        Path("05 Cowboy Up.mp3"),
        tag_title="Should've Been a Cowboy",
        tag_artist="Toby Keith",
        candidate=cowboy,
    )
    assert reason is not None and reason[0] == "filename_title_names_another_song"
    drifters = SimpleNamespace(
        **{**vars(candidate), "title": "Please Stay", "artist": "The Drifters"}
    )
    reason = decline(
        Path("04 Jack Ely - Louie, Louie.mp3"),
        tag_title="Please Stay",
        tag_artist="The Drifters",
        candidate=drifters,
    )
    assert reason is not None and reason[0] == "filename_names_another_act_and_song"
