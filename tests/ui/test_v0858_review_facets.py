"""0.8.58: the filters rail's facets, counts and summary.

The rail filters the proposal list (AND across groups, OR within a group) and counts every
entry under the other filters from bit sets made off the GUI thread (``ui/review_facets.py``).
These tests check the bit sets against a plain loop over the rows, and that a count and a filter
over a large synthetic queue (50,000 rows) stay well inside the GUI thread's 50 ms budget.
Everything here is synthetic and in memory.
"""

from __future__ import annotations

import json
import random
import time
from dataclasses import replace
from itertools import combinations
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from beatneat.domain.identification import ReviewQueueItem
from beatneat.ui.review_bulk import (
    SUMMARY_DETAIL_LIMIT,
    ReviewBulkBar,
    ReviewSelectionSummary,
    summarise_selection,
)
from beatneat.ui.review_facets import (
    BITS,
    FACETS,
    GROUPS,
    ReviewDynamic,
    ReviewQuery,
    bits_at,
    bits_of,
    changes_text,
    counts_for,
    evidence_text,
    facet_bits,
    facets_of,
    mask_percent,
    patched_facets,
    query_bits,
    row_facet_mask,
    sources_of,
    state_bits,
)

_ROWS = 50_000
# The GUI thread's budget for one count of every rail entry or one filter.
_BUDGET_SECONDS = 0.050


def _item(index: int, **changes: object) -> ReviewQueueItem:
    item = ReviewQueueItem(
        inventory_record_id=index + 1,
        path=str(Path("library") / f"Folder {index % 40}" / f"track-{index:05d}.mp3"),
        current_title=f"track {index}",
        current_artist="artist",
        current_album=f"Album {index % 40}",
        current_album_artist=None,
        current_track_number=None,
        current_track_total=None,
        current_disc_number=None,
        current_disc_total=None,
        top_candidate_id=f"candidate-{index}",
        proposed_title=f"Title {index}",
        proposed_artist="Artist",
        proposed_album=f"Album {index % 40}",
        confidence_score=(index % 100) / 100,
        candidate_count=1,
        review_state="required",
        provider="musicbrainz-deep-research",
        reason="synthetic",
    )
    return replace(item, **changes) if changes else item


@pytest.mark.parametrize(
    "stored",
    (
        None,
        '{"supports":{"song":["musicbrainz","fingerprint"]}}',
    ),
)
def test_unknown_provider_has_no_evidence_facets(stored: str | None) -> None:
    item = _item(1, provider="fake-musicbrainz-x", evidence_confidence_json=stored)
    mask = row_facet_mask(item, path_kind="none", attention=False, shown=0.99)
    assert not mask & 1 << BITS["evidence:musicbrainz"]
    assert not mask & 1 << BITS["evidence:fingerprint"]
    assert mask_percent(mask) is None
    summary = summarise_selection([item], [mask], threshold_percent=85)
    assert summary.confident == 0 and not summary.agree
    assert "unavailable" in dict(summary.look)[0]
    # A missing percentage is not a real 0 % score, even for a large selection.
    size = SUMMARY_DETAIL_LIMIT + 1
    large = summarise_selection([], [mask] * size, threshold_percent=0, count=size)
    assert large.confident == 0


def test_a_row_mask_names_its_changes_evidence_issues_and_confidence() -> None:
    document = json.dumps(
        {
            "v": 1,
            "model": "synthetic",
            "values": {"song": 0.9, "album": 0.8, "date": 0.7},
            "supports": {"song": ["fingerprint", "musicbrainz"], "album": ["discogs"]},
            "contradicts": {"date": ["store"]},
            "confident": [],
        }
    )
    item = _item(
        3,
        current_title="Old",
        proposed_title="New",
        current_album="Same",
        proposed_album="Same",
        proposed_date="2011",
        current_artwork_count=0,
        damaged_source=True,
        evidence_confidence_json=document,
    )
    mask = row_facet_mask(item, path_kind="move", attention=True, shown=0.867)

    assert mask & 1 << BITS["change:title"]
    assert mask & 1 << BITS["change:date"]
    assert not mask & 1 << BITS["change:album"]
    assert mask & 1 << BITS["change:path"] and mask & 1 << BITS["change:cover"]
    assert mask & 1 << BITS["issue:damaged"] and mask & 1 << BITS["attention"]
    assert mask & 1 << BITS["writes"]
    # The kinds that support it; a contradicting kind (the store) is not evidence for it.
    for kind in ("fingerprint", "musicbrainz", "discogs"):
        assert mask & 1 << BITS[f"evidence:{kind}"]
    assert not mask & 1 << BITS["evidence:store"]
    assert mask_percent(mask) == 86
    assert changes_text(mask, "move") == "Title · Artist · Date · Folder · Cover"
    assert changes_text(mask, "rename") == "Title · Artist · Date · File name · Cover"
    assert evidence_text(mask) == "Fingerprint · MusicBrainz · Discogs"
    # Without its evidence confidence, the provider says the kinds.
    plain = row_facet_mask(
        _item(4, provider="acoustid+musicbrainz"), path_kind="none", attention=False, shown=None
    )
    assert plain & 1 << BITS["evidence:fingerprint"]
    assert mask_percent(plain) is None
    assert (
        changes_text(
            row_facet_mask(
                _item(
                    5,
                    proposed_title="track 5",
                    proposed_album="Album 5",
                    proposed_artist="artist",
                    current_artwork_count=1,
                ),
                path_kind="none",
                attention=False,
                shown=0.5,
            ),
            "none",
        )
        == "No changes"
    )


def test_bit_sets_round_trip_rows() -> None:
    rows = [0, 3, 64, 65, 999]
    bits = bits_at(rows, 1000)
    assert sources_of(bits) == rows
    assert bits_of(bytes([1, 0, 1])) == 0b101
    assert sources_of(0) == []


def _naive(
    items: list[ReviewQueueItem],
    masks: list[int],
    query: ReviewQuery,
    threshold: int,
    held: set[int],
) -> list[int]:
    """The rows a query shows, worked out one row at a time (the bit sets' reference)."""

    def entry(position: int, key: str) -> bool:
        mask = masks[position]
        percent = mask_percent(mask)
        low = percent is None or percent < threshold
        if key == "issue:low":
            return low
        if key == "issue:held":
            return position in held
        if key == "issue:copy":
            song = (items[position].proposed_artist, items[position].proposed_title)
            return (
                sum(1 for other in items if (other.proposed_artist, other.proposed_title) == song)
                > 1
            )
        if key == "queue:albums":
            return False  # every folder's tracks propose one album here
        if key == "queue:look":
            return low or bool(mask & (1 << BITS["issue:damaged"] | 1 << BITS["attention"]))
        if key == "queue:strong":
            return (
                bool(mask & 1 << BITS["writes"])
                and not low
                and not mask & (1 << BITS["issue:damaged"] | 1 << BITS["attention"])
                and position not in held
            )
        return bool(mask & 1 << BITS[key])

    shown = []
    for position in range(len(items)):
        groups: dict[str, list[str]] = {}
        for key in query.facets:
            groups.setdefault(key.partition(":")[0], []).append(key)
        if all(any(entry(position, key) for key in keys) for keys in groups.values()):
            shown.append(position)
    return shown


def test_filters_combine_and_across_groups_and_or_within_one() -> None:
    random.seed(58)
    items = [
        _item(
            index,
            current_title=random.choice(["a", f"Title {index}"]),
            current_artwork_count=random.choice([0, 1]),
            damaged_source=random.random() < 0.1,
            provider=random.choice(
                ["musicbrainz-deep-research", "discogs-release-proof", "acoustid+musicbrainz"]
            ),
        )
        for index in range(400)
    ]
    masks = [
        row_facet_mask(
            item,
            path_kind=random.choice(["none", "rename", "move"]),
            attention=random.random() < 0.1,
            shown=random.random(),
        )
        for item in items
    ]
    facets = facets_of(
        masks,
        items,
        folders=[str(Path(item.path).parent) for item in items],
        decide=[True] * len(items),
        awaits_apply=[False] * len(items),
        applied=[False] * len(items),
    )
    held = {5, 17, 300}
    dynamic = ReviewDynamic(threshold_percent=85, held=bits_at(held, len(items)))
    keys = ["change:title", "change:cover", "evidence:discogs", "issue:low", "issue:held"]
    for size in (1, 2, 3):
        for chosen in combinations(keys, size):
            query = ReviewQuery(facets=frozenset(chosen))
            assert sources_of(query_bits(facets, query, dynamic)) == _naive(
                items, masks, query, 85, held
            ), chosen
    # A count is the rows an entry would show beside the other groups' choices.
    query = ReviewQuery(facets=frozenset({"change:title", "evidence:discogs"}))
    counts = counts_for(facets, query, dynamic)
    assert counts["shown"] == len(_naive(items, masks, query, 85, held))
    assert counts["change:cover"] == len(
        _naive(
            items,
            masks,
            ReviewQuery(facets=frozenset({"change:cover", "evidence:discogs"})),
            85,
            held,
        )
    )
    assert counts["evidence:musicbrainz"] == len(
        _naive(
            items,
            masks,
            ReviewQuery(facets=frozenset({"change:title", "evidence:musicbrainz"})),
            85,
            held,
        )
    )
    assert counts["state:decide"] == counts["shown"]
    assert counts["state:skipped"] == 0


def test_cross_row_facets_find_copies_and_albums_that_disagree() -> None:
    items = [
        _item(0, proposed_title="Song", proposed_album="One"),
        _item(1, proposed_title="Song", proposed_album="One"),
        _item(2, proposed_title="Other", proposed_album="One"),
        # One folder, one current album, two proposed albums: they disagree.
        _item(3, path="library/F/a.mp3", current_album="X", proposed_album="X"),
        _item(4, path="library/F/b.mp3", current_album="X", proposed_album="Y"),
        _item(5, path="library/G/c.mp3", current_album="X", proposed_album="Z"),
    ]
    masks = [row_facet_mask(item, path_kind="none", attention=False, shown=0.9) for item in items]
    facets = facets_of(
        masks,
        items,
        folders=[str(Path(item.path).parent) for item in items],
        decide=[True] * 6,
        awaits_apply=[False] * 6,
        applied=[False] * 6,
    )
    assert sources_of(facets.bits["issue:copy"]) == [0, 1]
    assert sources_of(facets.bits["queue:albums"]) == [3, 4]


def test_counts_and_filters_of_a_large_queue_take_milliseconds() -> None:
    random.seed(300)
    items = [_item(index) for index in range(_ROWS)]
    entries = [bit for key, bit in BITS.items() if key.startswith(("change:", "evidence:"))]
    masks = []
    for _index in range(_ROWS):
        mask = 0
        for bit in random.sample(entries, 4):
            mask |= 1 << bit
        if random.random() < 0.05:
            mask |= 1 << BITS["issue:damaged"]
        mask |= 1 << BITS["writes"]
        masks.append(mask | random.randrange(101) << 32)
    started = time.perf_counter()
    facets = facets_of(
        masks,
        items,
        folders=[str(Path(item.path).parent) for item in items],
        decide=[index % 3 != 0 for index in range(_ROWS)],
        awaits_apply=[index % 3 == 0 for index in range(_ROWS)],
        applied=[False] * _ROWS,
    )
    built = time.perf_counter() - started
    # Made once per queue read, off the GUI thread: seconds at most even for 50,000 rows.
    assert built < 10.0
    dynamic = ReviewDynamic(
        threshold_percent=85,
        held=bits_at(range(0, _ROWS, 97), _ROWS),
        skipped=bits_at(range(1, _ROWS, 89), _ROWS),
        search=bits_at(range(0, _ROWS, 2), _ROWS),
    )
    query = ReviewQuery(
        state="decide",
        facets=frozenset({"change:album", "change:title", "evidence:musicbrainz", "issue:low"}),
    )
    timings = []
    for _round in range(5):
        started = time.perf_counter()
        counts = counts_for(facets, query, dynamic)
        timings.append(time.perf_counter() - started)
    assert min(timings) < _BUDGET_SECONDS, timings
    assert set(counts) >= set(FACETS) | {"shown", "state:decide", "state:skipped"}
    filters = []
    for _round in range(5):
        started = time.perf_counter()
        shown = sources_of(query_bits(facets, query, dynamic))
        filters.append(time.perf_counter() - started)
    assert min(filters) < _BUDGET_SECONDS, filters
    assert len(shown) == counts["shown"]
    assert shown == sorted(shown)  # queue order
    # A bit set per rail entry and per state covers every row the masks describe.
    for group in GROUPS:
        for facet in group.facets:
            assert facet_bits(facets, facet.key, dynamic) >> _ROWS == 0
    assert state_bits(facets, "all", dynamic).bit_count() == _ROWS
    assert state_bits(facets, "kept", dynamic) == 0


def test_an_in_place_patch_equals_the_bit_sets_made_again() -> None:
    items = [_item(index) for index in range(64)]
    masks = [row_facet_mask(item, path_kind="none", attention=False, shown=0.5) for item in items]
    folders = [str(Path(item.path).parent) for item in items]
    decide = [True] * 64
    awaits = [False] * 64
    applied = [False] * 64
    facets = facets_of(
        masks, items, folders=folders, decide=decide, awaits_apply=awaits, applied=applied
    )
    masks[7] = row_facet_mask(
        replace(items[7], current_artwork_count=1, damaged_source=True),
        path_kind="rename",
        attention=False,
        shown=0.99,
    )
    decide[7], awaits[7] = False, True
    patched = patched_facets(
        facets, {7: masks[7]}, decide=decide, awaits_apply=awaits, applied=applied
    )
    again = facets_of(
        masks, items, folders=folders, decide=decide, awaits_apply=awaits, applied=applied
    )
    assert patched.bits == again.bits
    assert patched.percents == again.percents
    assert patched.states == again.states


def test_a_selection_summary_says_what_is_shared_and_who_needs_a_look() -> None:
    rows = [
        _item(0, current_album=None, proposed_album="Back Roads", proposed_date="1978"),
        _item(1, current_album=None, proposed_album="Back Roads", proposed_date="1978"),
        _item(2, current_album=None, proposed_album="Back Roads", proposed_date="1978"),
        _item(3, current_album=None, proposed_album="Back Roads (Live)", proposed_date="1978"),
        _item(4, current_album=None, proposed_album="Back Roads", proposed_date="1978"),
    ]
    masks = [
        row_facet_mask(
            item,
            path_kind="move" if index == 1 else "none",
            attention=False,
            shown=0.98 if index != 2 else 0.6,
        )
        for index, item in enumerate(rows)
    ]
    summary = summarise_selection(rows, masks, threshold_percent=85)
    assert summary.count == 5 and summary.detailed
    assert ("Date", "1978") in summary.shared
    assert "Album has 2 proposed values" in summary.differs
    assert "1 track also changes its file name or folder" in summary.differs
    assert summary.confident == 4
    reasons = dict(summary.look)
    assert reasons[2] == "it is below your confidence threshold"
    assert reasons[3] == "it proposes another album"
    assert summary.agree == (0, 1, 4)
    # A selection too large to compare value by value is counted from its masks.
    large = summarise_selection(
        [],
        [masks[0]] * (SUMMARY_DETAIL_LIMIT + 1),
        threshold_percent=85,
        count=SUMMARY_DETAIL_LIMIT + 1,
    )
    assert not large.detailed and large.confident == SUMMARY_DETAIL_LIMIT + 1


@pytest.mark.parametrize(
    ("agreement", "matching", "calls_outliers"),
    [
        ("more_than_half", 6, False),
        ("more_than_half", 7, True),
        ("two_thirds", 7, False),
        ("two_thirds", 8, True),
        ("three_quarters", 8, False),
        ("three_quarters", 9, True),
        ("all_tracks", 11, False),
        ("all_tracks", 12, False),
    ],
)
def test_review_album_agreement_uses_exact_twelve_track_cutoffs(
    agreement: str, matching: int, calls_outliers: bool
) -> None:
    rows = [
        _item(
            index, current_album=None, proposed_album="First Light" if index < matching else "Other"
        )
        for index in range(12)
    ]
    masks = [row_facet_mask(row, path_kind="none", attention=False, shown=0.98) for row in rows]
    summary = summarise_selection(rows, masks, threshold_percent=85, album_agreement=agreement)
    expected = tuple(range(matching, len(rows))) if calls_outliers else ()
    assert (
        tuple(index for index, reason in summary.look if reason == "it proposes another album")
        == expected
    )
    qualifies = calls_outliers or matching == len(rows)
    assert summary.agree == (tuple(range(matching)) if qualifies else ())
    assert (summary.album_agreement_note is None) == qualifies
    if (agreement, matching) == ("more_than_half", 6):
        assert summary.album_agreement_note == "No album reaches more than half of these tracks."


@pytest.mark.parametrize("has_album", [True, False])
def test_the_review_leaves_normal_approval_available_without_album_agreement(
    qtbot: QtBot, has_album: bool
) -> None:
    albums = ("First Light", "Back Roads") if has_album else (None, None)
    rows = [_item(index, proposed_album=albums[index // 6]) for index in range(12)]
    masks = [row_facet_mask(row, path_kind="none", attention=False, shown=0.98) for row in rows]
    summary = summarise_selection(rows, masks, threshold_percent=85)
    overview = ReviewSelectionSummary()
    qtbot.addWidget(overview)
    overview.set_summary(summary, threshold_percent=85)
    assert not overview.agreement_note.isHidden()
    assert overview.agreement_note.text() == "No album reaches more than half of these tracks."
    assert overview.approve_agreeing_button.isHidden()
    assert not overview.approve_agreeing_button.isEnabled()

    bulk = ReviewBulkBar()
    qtbot.addWidget(bulk)
    bulk.set_selection(len(rows))
    assert bulk.approve_button.isEnabled()
    assert bulk.approve_button.text() == "Approve 12"


def test_warning_visible_at_high_confidence_and_excluded_from_bulk() -> None:
    from beatneat.application.review_rows import review_item_can_approve_in_bulk
    from beatneat.domain.musicbrainz_recheck import RECHECK_MARKER

    for row in (
        _item(98, reason=RECHECK_MARKER),
        _item(98, unreadable_phrase="The audio could not be read."),
        _item(98, duration_kind="mismatch", duration_phrase="The lengths differ."),
    ):
        mask = row_facet_mask(row, path_kind="none", attention=False, shown=0.98)
        assert mask & (1 << BITS["attention"])
        assert not review_item_can_approve_in_bulk(row)
    from beatneat.application.review_warnings import approval_warnings

    assert not approval_warnings(_item(98, duration_kind="header", duration_phrase="Header"))
