"""0.7.91: findings from a review of research proposals.

* A proposal's album title is its release's own title, not the release group's
  (``album_title_source``): "Phil Seymour 1", "Na Na Hey Hey Kiss Him Goodbye" for Steam's
  "Steam" and "R" for "Rated R" would have been written.
* A catalog-only album proposal (the catalog's placeholder date and spelling, #903) gives way to a
  MusicBrainz release of the same album.
* When the tag year or a chart folder dates the original, a re-recording or a later reissue of
  the same album no longer leads (``album_choice_tag_year_original``; 70 rows were flagged).

Synthetic data only; no provider is contacted.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.deep_research_service import (
    _review_queue_score,
    _with_real_release_lead,
    _with_tag_year_original_first,
    curation_rules_0791_may_change,
)
from beatneat.application.release_policy import (
    ALBUM_CHOICE_RESEARCH_FIELDS,
    CATALOG_ONLY_MARKER,
    CATALOG_ONLY_PROVIDER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    FINGERPRINT_DISAGREES_MARKER,
    REAL_RELEASE_LEAD_MARKER,
    TAG_YEAR_ORIGINAL_FIRST_MARKER,
    AlbumChoicePolicy,
    album_title_source,
    original_album_display_title,
    release_group_display_title,
)
from beatneat.config import UserSettings
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.musicbrainz import MusicBrainzRelease

_NOW = datetime(2026, 10, 31, tzinfo=UTC)


def _release(title: str, group_title: str | None) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        "release-1",
        title,
        "1981",
        "US",
        "Official",
        "group-1",
        group_title,
        "1981",
        (),
        "Album",
        "Phil Seymour",
    )


def _proposal(
    album: str,
    date: str,
    *,
    title: str = "Sugar, Sugar",
    artist: str = "The Archies",
    provider: str = "musicbrainz-deep-research",
    summary: str = "Deep Research used tags. Human review remains required.",
    confidence: float = 0.9,
    rank: int = 1,
    release_id: str | None = "release-1",
) -> CandidateProposal:
    return CandidateProposal(
        provider=provider,
        provider_recording_id="recording-1",
        provider_release_id=release_id,
        title=title,
        artist=artist,
        album=album,
        release_group_id=f"group-{album}",
        release_date=date,
        original_release_date=date,
        edition="US · Official",
        source_url=None,
        confidence_score=confidence,
        rank=rank,
        query_summary=summary,
        retrieved_at=_NOW,
        recording_confidence_score=confidence,
        release_confidence_score=0.45,
    )


# ---- the release's own album title -----------------------------------------------------------


def test_the_settings_and_the_research_stamp() -> None:
    settings = UserSettings()
    assert settings.album_title_source == "release_title"
    assert settings.album_choice_tag_year_original == "original_first"
    assert DEFAULT_ALBUM_CHOICE_POLICY.album_title_source == "release_title"
    assert DEFAULT_ALBUM_CHOICE_POLICY.tag_year_original == "original_first"
    assert {"album_title_source", "tag_year_original"} <= set(ALBUM_CHOICE_RESEARCH_FIELDS)
    changed = AlbumChoicePolicy(album_title_source="release_group_title")
    assert changed.research_stamp != DEFAULT_ALBUM_CHOICE_POLICY.research_stamp


@pytest.mark.parametrize(
    ("title", "group_title", "own_title"),
    [
        # The release group named after another edition or a shortening.
        ("Phil Seymour", "Phil Seymour 1", "Phil Seymour"),
        ("Steam", "Na Na Hey Hey Kiss Him Goodbye", "Steam"),
        ("Rated R", "R", "Rated R"),
        # A trailing edition qualifier is no part of the title; a version is.
        ("Rumours (Super Deluxe Edition)", "Rumours", "Rumours"),
        ("Tapestry (2011 Remaster)", "Tapestry", "Tapestry"),
        ("Thriller [Bonus Tracks]", None, "Thriller"),
        ("MTV Unplugged (Acoustic Version)", None, "MTV Unplugged (Acoustic Version)"),
        # The release is no edition of the album under its own name: the group names it.
        ("Blues Masters, Volume 10", "Portraits in Blues", "Portraits in Blues"),
        ("As Clean as They Wanna Be", "As Nasty as They Wanna Be", "As Nasty as They Wanna Be"),
        # No release title: the group's.
        ("", "Fallback", "Fallback"),
    ],
)
def test_the_album_title_is_the_releases_own(
    title: str, group_title: str | None, own_title: str
) -> None:
    release = _release(title, group_title)
    assert original_album_display_title(release) == own_title
    assert original_album_display_title(release, source="release_title") == own_title
    before = release_group_display_title(release)
    assert original_album_display_title(release, source="release_group_title") == before
    with album_title_source("release_group_title"):
        assert original_album_display_title(release) == before
    assert original_album_display_title(release) == own_title


def test_the_release_group_title_as_before() -> None:
    assert release_group_display_title(_release("Steam", "Na Na Hey Hey Kiss Him Goodbye")) == (
        "Na Na Hey Hey Kiss Him Goodbye"
    )
    # A reissue suffix the release lacks is still not added.
    assert release_group_display_title(_release("Rumours", "Rumours (Deluxe Edition)")) == (
        "Rumours"
    )


# ---- a catalog-only album gives way to a MusicBrainz release ---------------------------------


def _catalog_only(album: str = "Phil Seymour", date: str = "1981-01-01") -> CandidateProposal:
    return _proposal(
        album,
        date,
        title="Precious to Me",
        artist="Phil Seymour",
        provider=CATALOG_ONLY_PROVIDER,
        summary=f"Deep Research completed; {CATALOG_ONLY_MARKER}",
        confidence=0.95,
        release_id=None,
    )


def test_a_catalog_only_album_gives_way_to_a_musicbrainz_release_of_it() -> None:
    real = _proposal(
        "Phil Seymour", "1981", title="Precious to Me", artist="Phil Seymour", rank=2,
        confidence=0.8,
    )  # fmt: skip
    first, second = _with_real_release_lead((_catalog_only(), real))

    assert (first.provider, first.release_date) == ("musicbrainz-deep-research", "1981")
    assert REAL_RELEASE_LEAD_MARKER in first.query_summary
    assert (first.rank, second.rank) == (1, 2)
    assert second.provider == CATALOG_ONLY_PROVIDER
    # First in Review too (the queue orders by confidence and release bonus).
    assert _review_queue_score(first) > _review_queue_score(second)


def test_a_catalog_only_album_stays_without_a_release_of_the_same_album() -> None:
    other = _proposal("Precious to Me", "1981", title="Precious to Me", artist="Phil Seymour")
    proposals = (_catalog_only(), replace(other, rank=2))
    assert _with_real_release_lead(proposals) == proposals
    another_act = replace(other, album="Phil Seymour", artist="Someone Else", rank=2)
    assert _with_real_release_lead((_catalog_only(), another_act))[0].provider == (
        CATALOG_ONLY_PROVIDER
    )


# ---- the original the tag year or a chart folder dates ---------------------------------------


def _inventory(
    *, date: str | None = "1969", folder: str = "Archies", title: str = "Sugar, Sugar"
) -> Any:
    return SimpleNamespace(
        date=date,
        path=Path("C:/Music") / folder / f"The Archies - {title}.mp3",
        title=title,
        artist="The Archies",
    )


def _rerecording_first() -> tuple[CandidateProposal, ...]:
    return (
        _proposal(
            "Sugar Sugar: Acoustic", "1995", title="Sugar, Sugar (Acoustic)", confidence=0.95
        ),
        _proposal("Sunshine", "1971", rank=2, confidence=0.7),
        _proposal("Everything's Archie", "1969", rank=3, confidence=0.6),
    )


def test_the_original_the_tag_year_dates_leads_over_a_rerecording() -> None:
    first, *rest = _with_tag_year_original_first(
        _inventory(), _rerecording_first(), DEFAULT_ALBUM_CHOICE_POLICY
    )

    # The earliest of the proposals dated by 1970 that is no re-recording.
    assert first.album == "Everything's Archie"
    assert TAG_YEAR_ORIGINAL_FIRST_MARKER in first.query_summary
    assert [item.album for item in rest] == ["Sugar Sugar: Acoustic", "Sunshine"]
    assert [item.rank for item in (first, *rest)] == [1, 2, 3]
    assert all(_review_queue_score(first) > _review_queue_score(item) for item in rest)


def test_a_chart_folders_year_dates_the_original_too() -> None:
    inventory = _inventory(date=None, folder="Billboard Hot 100 1969")
    first = _with_tag_year_original_first(
        inventory, _rerecording_first(), DEFAULT_ALBUM_CHOICE_POLICY
    )[0]
    assert first.album == "Everything's Archie"


def test_research_order_and_a_version_file_keep_research_s_lead() -> None:
    proposals = _rerecording_first()
    research_order = AlbumChoicePolicy(tag_year_original="research_order")
    assert _with_tag_year_original_first(_inventory(), proposals, research_order) == proposals
    acoustic_file = _inventory(title="Sugar, Sugar (Acoustic)")
    assert (
        _with_tag_year_original_first(acoustic_file, proposals, DEFAULT_ALBUM_CHOICE_POLICY)
        == proposals
    )
    # No tag year and no chart folder: nothing dates the original.
    undated = _inventory(date=None)
    assert _with_tag_year_original_first(undated, proposals, DEFAULT_ALBUM_CHOICE_POLICY) == (
        proposals
    )


def test_the_original_must_be_the_acts_and_not_refuted_by_the_fingerprint() -> None:
    lead, _later, original = _rerecording_first()
    other_act = replace(original, artist="Wilson Pickett")
    assert _with_tag_year_original_first(
        _inventory(), (lead, other_act), DEFAULT_ALBUM_CHOICE_POLICY
    ) == (lead, other_act)
    refuted = replace(original, query_summary=f"Deep Research; {FINGERPRINT_DISAGREES_MARKER}")
    assert _with_tag_year_original_first(
        _inventory(), (lead, refuted), DEFAULT_ALBUM_CHOICE_POLICY
    ) == (lead, refuted)


def test_a_later_album_decided_by_the_rules_is_never_displaced_but_a_reissue_is() -> None:
    # A duet's or a single's later album (no re-recording, another album) stays first.
    later_album = _proposal("Through the Fire", "1994", title="A Whole New World")
    single = _proposal("A Whole New World", "1992", title="A Whole New World", rank=2)
    inventory = _inventory(date="1992", title="A Whole New World")
    assert _with_tag_year_original_first(
        inventory, (later_album, single), DEFAULT_ALBUM_CHOICE_POLICY
    ) == (later_album, single)
    # A reissue of the album the tag year dates gives way to the original edition.
    reissue = _proposal("Tapestry", "1999", title="It's Too Late", artist="Carole King")
    original = _proposal("Tapestry", "1971", title="It's Too Late", artist="Carole King", rank=2)
    carole = SimpleNamespace(
        date="1971", path=Path("C:/Music/Carole King - It's Too Late.mp3"), title="It's Too Late"
    )
    first, second = _with_tag_year_original_first(
        carole,  # type: ignore[arg-type]
        (reissue, original),
        DEFAULT_ALBUM_CHOICE_POLICY,
    )
    assert (first.release_date, second.release_date) == ("1971", "1999")


def test_resolver_36_researches_the_saved_runs_group_37_changes() -> None:
    def saved(proposal: CandidateProposal) -> Any:
        return SimpleNamespace(**{
            name: getattr(proposal, name)
            for name in (
                "provider", "provider_release_id", "title", "artist", "album", "rank",
                "query_summary", "release_date", "original_release_date",
                "release_track_number",
            )
        })  # fmt: skip

    real = _proposal("Phil Seymour", "1981", title="Precious to Me", artist="Phil Seymour", rank=2)
    assert curation_rules_0791_may_change([saved(_catalog_only()), saved(real)])
    assert not curation_rules_0791_may_change(
        [saved(_catalog_only()), saved(replace(real, album="Another"))]
    )
    record = SimpleNamespace(
        date="1969",
        path=Path("C:/Music/The Archies - Sugar, Sugar.mp3"),
        title="Sugar, Sugar",
    )
    runs = [saved(item) for item in _rerecording_first()]
    assert curation_rules_0791_may_change(runs, record)
    assert not curation_rules_0791_may_change(runs[1:], record)
