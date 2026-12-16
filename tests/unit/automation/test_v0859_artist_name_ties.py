"""0.8.59: an artist's name never depends on the order the disk lists the files.

A scan reads each folder in the order the operating system lists it, and that order differs
between computers (ext4 orders a folder by a hash with a per-disk seed). The artist-name audit
named an identity that needs a decision by its most common spelling, and between equally common
spellings it took the one read first: "The Kingsmen" on one computer, "Kingsmen" on another. Ties
now go by the names themselves (casefolded, a leading "The", "A" or "An" ignored, then the exact
text), and tied MusicBrainz evidence by its id. These tests read the same synthetic library with
its folders listed in both orders. Nothing touches a real file.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0746_artist_names import _library

from beatneat.application.artist_names import (
    AliasGraph,
    IdentityAnalysis,
    ResearchEvidence,
    _musicbrainz_for,
    most_common_name,
    tie_order,
)
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.domain.artist_names import CanonicalDecision
from beatneat.filesystem import discovery

ORDERS = ("by name", "reversed")


@pytest.fixture(autouse=True)
def _fresh() -> None:
    invalidate_artist_name_model_cache()


def _listed_in(monkeypatch: pytest.MonkeyPatch, order: str) -> dict[str, list[str]]:
    """Make the scan list every folder in ``order``; returns what it listed, by folder name."""

    listed: dict[str, list[str]] = {}
    original = discovery._open_folder

    def ordered(directory: Path, **kwargs: Any) -> Any:
        entries = original(directory, **kwargs)
        if entries is None:
            return None
        reverse = order != ORDERS[0]
        ordered_entries = sorted(entries, key=lambda entry: entry[1].name, reverse=reverse)
        listed[directory.name] = [entry[1].name for entry in ordered_entries]
        return iter(ordered_entries)

    monkeypatch.setattr(discovery, "_open_folder", ordered)
    return listed


def _identity(spellings: list[tuple[str, int]], **fields: Any) -> IdentityAnalysis:
    return IdentityAnalysis(
        key="kingsmen",
        decision=fields.pop(
            "decision", CanonicalDecision(canonical=None, source=None, status="needs_decision")
        ),
        spellings=Counter(dict(spellings)),
        field_counts={"artist": Counter(), "album_artist": Counter()},
        **fields,
    )


@pytest.mark.parametrize("order", ORDERS)
def test_a_tied_artist_has_one_name_whatever_order_the_disk_lists_its_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, order: str
) -> None:
    listed = _listed_in(monkeypatch, order)
    service, _root, _plex = _library(tmp_path, plex_enabled=True)
    try:
        audit = service.audit_artist_names(identity_ids=["k:kingsmen"])
    finally:
        service.close()

    # The scan really read the folder in this order.
    first = "Kingsmen - Money.mp3" if order == ORDERS[0] else "The Kingsmen - Louie Louie.mp3"
    assert listed["Kingsmen"][0] == first
    (kingsmen,) = audit["items"]
    counts = {spelling["value"]: spelling["files"] for spelling in kingsmen["spellings"]}
    assert set(counts) == {"Kingsmen", "The Kingsmen"}
    assert counts["Kingsmen"] == counts["The Kingsmen"]  # a tie
    assert kingsmen["status"] == "needs_decision" and kingsmen["canonical"] is None
    assert kingsmen["name"] == "Kingsmen"


@pytest.mark.parametrize(
    ("spellings", "expected"),
    [
        ([("The Kingsmen", 2), ("Kingsmen", 2)], "Kingsmen"),
        ([("A Flock of Seagulls", 1), ("Flock of Seagulls", 1)], "A Flock of Seagulls"),
        ([("an Emotional Fish", 1), ("An Emotional Fish", 1)], "An Emotional Fish"),
        ([("Kingsmen", 1), ("The Kingsmen", 3)], "The Kingsmen"),  # more files still win
    ],
)
def test_the_name_of_an_undecided_artist_does_not_follow_the_reading_order(
    spellings: list[tuple[str, int]], expected: str
) -> None:
    for reading in (spellings, spellings[::-1]):
        assert _identity(reading).display_name == expected
        assert most_common_name(dict(reading)) == expected


def test_the_tie_order_ignores_case_and_a_leading_article_then_keeps_the_exact_text() -> None:
    assert tie_order("The Kingsmen") == ("kingsmen", "The Kingsmen")
    assert tie_order("An Emotional Fish") == ("emotional fish", "An Emotional Fish")
    assert tie_order("A") == ("a", "A")  # an article alone stays a name
    assert tie_order("Theatre of Hate") == ("theatre of hate", "Theatre of Hate")
    assert most_common_name({}) is None


def test_tied_musicbrainz_evidence_is_listed_by_id_whatever_order_it_was_read_in() -> None:
    decision = CanonicalDecision(canonical="Kingsmen", source="majority", status="ok")
    for evidence in (Counter({"mbid-b": 1, "mbid-a": 1}), Counter({"mbid-a": 1, "mbid-b": 1})):
        identity = _identity([("Kingsmen", 1)], decision=decision, musicbrainz_ids=evidence)
        listed = identity.document()["musicbrainz_evidence"]
        assert [item["artist_id"] for item in listed] == ["mbid-a", "mbid-b"]
        found = _musicbrainz_for(
            "kingsmen", {"Kingsmen": 1}, evidence, ResearchEvidence(), AliasGraph(), {}
        )
        assert [artist.mbid for artist in found] == ["mbid-a", "mbid-b"]
