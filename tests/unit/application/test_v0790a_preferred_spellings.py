"""0.7.90 (part A, ruling af): the band's preferred spelling of its name ("98°", not "98 Degrees").

Rule (af): an artist's name takes the band's preferred spelling. It
is an override in the artist-name authority (0.7.46; explicit overrides already win, e.g.
Bachman-Turner Overdrive): ``artist_name_preferred_spellings`` lists "variant = preferred" pairs
(98 Degrees = 98° by default); the variant joins the preferred spelling's identity, whose
canonical spelling is the preferred one ahead of Plex, MusicBrainz and the majority, so the
artist-name unification (``library.artist_names.unify.*``) writes it library-wide and approvals
and Full Auto converge to it.
"""

from __future__ import annotations

import pytest
from tests.unit.application.test_v0746_artist_name_model import _library, _plex

from beatneat.application.artist_names import ResearchEvidence, build_model
from beatneat.automation.artist_name_operations import preferred_spellings_of
from beatneat.config import UserSettings
from beatneat.domain.artist_names import (
    NO_PREFERRED_SPELLINGS,
    PreferredSpellings,
    artist_spelling_key,
)
from beatneat.domain.curation_rules import preferred_spellings, preferred_spellings_text

DEGREE = "98°"


def test_the_default_lists_98_degrees() -> None:
    settings = UserSettings()
    assert preferred_spellings(settings.artist_name_preferred_spellings) == (
        ("98 Degrees", DEGREE),
    )
    found = preferred_spellings_of(settings)
    assert found.spelling("98 degrees") == DEGREE
    assert found.spelling(DEGREE) == DEGREE
    assert found.key("98 Degrees") == artist_spelling_key(DEGREE)
    assert found.spelling("Boyz II Men") is None


def test_the_setting_is_validated() -> None:
    assert preferred_spellings("98 Degrees => 98°;\nThree Dog Nite = Three Dog Night") == (
        ("98 Degrees", DEGREE),
        ("Three Dog Nite", "Three Dog Night"),
    )
    assert preferred_spellings_text([("A", "B")]) == "A = B"
    assert preferred_spellings("") == ()
    for bad in ("98 Degrees", "= 98°", "A = B; a = C"):
        with pytest.raises(ValueError):
            UserSettings(artist_name_preferred_spellings=bad)


def test_the_unification_writes_the_preferred_spelling_library_wide() -> None:
    library = _library([("98 Degrees", "98 Degrees", 3), (DEGREE, DEGREE, 1)])
    model = build_model(
        library=library,
        plex_items=[_plex("1", "98 Degrees", guid="plex://artist/98")],
        research=ResearchEvidence(),
        preferred=PreferredSpellings.of([("98 Degrees", DEGREE)]),
    )
    identity = model.identities[artist_spelling_key(DEGREE)]
    assert identity.decision.canonical == DEGREE
    assert identity.decision.source == "user_override"
    plans = {(plan.field, plan.value): plan for plan in identity.variants}
    for field in ("artist", "album_artist"):
        plan = plans[(field, "98 Degrees")]
        assert plan.target == DEGREE and plan.variant_class == "auto"
        assert plan.kinds == ("preferred_spelling",)
    assert model.target_for("artist", "98 degrees") is not None
    assert model.target_for("artist", "98 degrees").target == DEGREE  # type: ignore[union-attr]
    # Without the preferred spelling the two stay apart and the Plex name wins its identity.
    plain = build_model(library=library, preferred=NO_PREFERRED_SPELLINGS)
    assert artist_spelling_key("98 Degrees") in plain.identities
    assert artist_spelling_key(DEGREE) in plain.identities
