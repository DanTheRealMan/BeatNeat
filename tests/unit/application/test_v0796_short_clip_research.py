"""The 0.7.96 merge: part B's containment matching of short clips joins research 40.

Part B matches a fingerprinted clip under 30 s inside the longer copy that contains it (copy
lookups, identity checks, twins, research), so a saved run of such a clip from resolver 39 or
older may change. Part A's resolver 40 researches again only the runs its ``may change`` check
names; the merge adds the short clips to that check (``short_clip_containment_may_change``).
"""

from types import SimpleNamespace

import pytest

from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    curation_rules_0796_may_change,
    settled_deep_research_resolver_versions,
    short_clip_containment_may_change,
)
from beatneat.application.library_copies import SHORT_CLIP_SECONDS


def _lead(summary: str = "Deep Research used tags.") -> SimpleNamespace:
    return SimpleNamespace(
        provider="musicbrainz-deep-research",
        album="The Simpsons Sing the Blues",
        title="Homer's Beer Song",
        artist="The Simpsons",
        rank=1,
        query_summary=summary,
    )


def _record(seconds: float | None, *, fingerprint: str | None = "AQAAfingerprint") -> object:
    return SimpleNamespace(
        duration_seconds=seconds,
        header_duration_seconds=seconds,
        fingerprint=fingerprint,
        album=None,
        album_artist=None,
        artist=None,
        title=None,
    )


@pytest.mark.parametrize("seconds", [3.2, 19.8, SHORT_CLIP_SECONDS - 0.1])
def test_a_fingerprinted_short_clip_is_researched_again(seconds: float) -> None:
    record = _record(seconds)
    assert short_clip_containment_may_change(record)
    # Whatever the saved run proposed (or with no proposal at all).
    assert curation_rules_0796_may_change([_lead()], record)
    assert curation_rules_0796_may_change([], record)
    assert curation_rules_0796_may_change(
        [SimpleNamespace(provider="acoustid+musicbrainz", rank=1, query_summary="")], record
    )


@pytest.mark.parametrize(
    "record",
    [
        None,
        _record(SHORT_CLIP_SECONDS),
        _record(39.8),
        _record(19.8, fingerprint=None),
        _record(None),
        _record(0.0),
    ],
)
def test_other_sources_keep_part_a_judgement(record: object) -> None:
    assert not short_clip_containment_may_change(record)
    # Part A's judgement of the lead alone: a lead no ruling of the ninth set touches stays.
    assert not curation_rules_0796_may_change([_lead()], record)


def test_settled_research_of_a_short_clip_needs_resolver_40() -> None:
    """A resolver-39 run of a 19.8 s clip is no longer the answer; the same run of a whole song
    still is (only resolver 40's own run settles the clip, so it is researched once)."""

    candidates = [_lead()]
    clip = settled_deep_research_resolver_versions(19.8, 19.8, candidates, _record(19.8))
    assert clip == (
        DEEP_RESEARCH_RESOLVER_VERSION,
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
    )

    song = settled_deep_research_resolver_versions(214.0, 214.0, candidates, _record(214.0))
    assert song[0] == DEEP_RESEARCH_RESOLVER_VERSION
    assert "39-owner-rulings-0795" in song

    unfingerprinted = settled_deep_research_resolver_versions(
        19.8, 19.8, candidates, _record(19.8, fingerprint=None)
    )
    assert "39-owner-rulings-0795" in unfingerprinted
