"""0.7.68: the Plex artist audit's identities carry the stored MusicBrainz name and artist ids.

The two-or-more-agent-matches merge rule (``plex_artist_merge_multi_match_spelling``) reads the
artist's MusicBrainz name and every MusicBrainz artist its files map to from what the tool
already stores (research evidence, the alias graph, the authority), never from a live lookup.
"""

from __future__ import annotations

from collections import Counter

from tests.unit.application.test_v0746_artist_name_model import _library, _plex

from beatneat.application.artist_names import ResearchEvidence, build_model
from beatneat.application.plex_artist_audit import IdentityResolver

PLEX = [
    _plex("248507", "The Kingsmen", "plex://artist/a"),
    _plex("203361", "Kingsmen", "plex://artist/b"),
]


def test_an_undecided_identity_keeps_its_musicbrainz_name_and_id() -> None:
    library = _library([("The Kingsmen", "The Kingsmen", 5), ("Kingsmen", "Kingsmen", 2)])
    research = ResearchEvidence(
        by_value={"The Kingsmen": Counter({"mb-kingsmen": 3})},
        names={"mb-kingsmen": "The Kingsmen"},
    )
    model = build_model(library=library, research=research, plex_items=PLEX)

    reference = IdentityResolver(model).resolve("Kingsmen")

    assert reference.key == "kingsmen" and reference.status == "needs_decision"
    assert reference.canonical is None
    assert reference.musicbrainz_name == "The Kingsmen"
    assert reference.musicbrainz_ids == ("mb-kingsmen",)


def test_every_musicbrainz_artist_of_the_files_is_listed_not_only_the_top_one() -> None:
    library = _library([("The Kingsmen", "The Kingsmen", 5), ("Kingsmen", "Kingsmen", 2)])
    research = ResearchEvidence(
        by_value={
            "The Kingsmen": Counter({"mb-kingsmen": 3}),
            "Kingsmen": Counter({"mb-other-kingsmen": 1}),
        },
        names={"mb-kingsmen": "The Kingsmen", "mb-other-kingsmen": "Kingsmen"},
    )
    model = build_model(library=library, research=research, plex_items=PLEX)

    reference = IdentityResolver(model).resolve("The Kingsmen")

    # The authority names the artist by its most-evidenced MusicBrainz artist ...
    assert reference.musicbrainz_id == "mb-kingsmen"
    # ... and the merge rule still sees that the files map to two MusicBrainz artists.
    assert reference.musicbrainz_ids == ("mb-kingsmen", "mb-other-kingsmen")


def test_without_research_there_is_no_musicbrainz_name() -> None:
    model = build_model(
        library=_library([("The Kingsmen", "The Kingsmen", 5), ("Kingsmen", "Kingsmen", 2)]),
        plex_items=PLEX,
    )
    reference = IdentityResolver(model).resolve("Kingsmen")
    assert reference.musicbrainz_name is None and reference.musicbrainz_ids == ()
