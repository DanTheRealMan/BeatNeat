"""0.7.87: a component larger than one batch is split along its whole albums.

Example: ``library.duplicates.remove.batches.preview`` of 83,149 files found one
folder/album-connected component of 51,133 files and 8,283 duplicate groups (mixed folders such
as ``My Music\\_Adult Contemporary`` and the Billboard collections linked its albums) and set it
aside as ``oversized`` without a word in the summary, so the run removed 2,095 copies. These
tests plan synthetic components of several thousand files: they split into several batches
within the limits, no album is ever split, an album's copies stay together, and every
duplicate group is planned exactly once: whole in one batch, or reported (refused and held, or
planned in parts), never dropped.
"""

from __future__ import annotations

import random
from collections import defaultdict

import pytest

from beatneat.application.batch_planning import (
    CUT_REASONS,
    BatchPlan,
    PlanItem,
    SplitPolicy,
    components,
    plan_batches,
    resplit_batch,
)

MAX_FILES = 1_024
MAX_GROUPS = 256


def _component(
    *,
    albums: int = 150,
    tracks: int = 12,
    compilations: int = 50,
    compilation_tracks: int = 8,
    loose: int = 400,
    seed: int = 3,
) -> tuple[list[PlanItem], dict[str, str]]:
    """Artist albums in two folders (Main Library and an iPod backup), a mixed folder holding
    small whole compilations whose tracks copy artist tracks, and loose copies in it.

    Every artist track is one duplicate group (its two album copies, the compilation copies and
    the loose copies of it), so the compilations link the albums into one component.
    """

    rng = random.Random(seed)
    units: dict[str, list[str]] = defaultdict(list)
    affinity: dict[str, str] = {}
    for album in range(albums):
        for folder in ("Main Library", "Device Copies"):
            for track in range(tracks):
                key = rf"M:\Music\{folder}\Artist {album:03d}\Album {album:03d}\{track:02d}.mp3"
                units[key] += [f"album:{folder}-{album}", f"cluster:{album}-{track}"]
                affinity[key] = f"album {album}|artist {album}"
    mixed = r"M:\Music\Main Library\My Music\_Adult Contemporary"
    for number in range(compilations):
        for track in range(compilation_tracks):
            # Overlapping windows of albums chain them all; every other track is any album's.
            album = (number * 3 + track // 2) % albums if track % 2 == 0 else rng.randrange(albums)
            song = rng.randrange(tracks)
            key = rf"{mixed}\Hits {number:02d} - {track:02d}.mp3"
            units[key] += [f"album:mixed-hits-{number}", f"cluster:{album}-{song}"]
            affinity[key] = f"hits {number}|various artists"
    for number in range(loose):
        album, song = rng.randrange(albums), rng.randrange(tracks)
        key = rf"{mixed}\Loose {number:04d}.mp3"
        units[key] += [f"cluster:{album}-{song}"]
        affinity[key] = f"album {album}|artist {album}"
    seen: set[str] = set()
    items: list[PlanItem] = []
    for key, found in units.items():
        groups = 0
        for unit in found:
            if unit.startswith("cluster:") and unit not in seen:
                seen.add(unit)
                groups = 1
        items.append(PlanItem(key=key, units=tuple(found), weight=1, groups=groups))
    return items, affinity


def _plan(items: list[PlanItem], affinity: dict[str, str], cut: str) -> BatchPlan:
    return plan_batches(
        items,
        max_weight=MAX_FILES,
        hard_max_weight=MAX_FILES,
        max_groups=MAX_GROUPS,
        hard_max_groups=MAX_GROUPS,
        split=SplitPolicy(
            atomic=lambda unit: unit.startswith("album:"),
            affinity=affinity,
            cut="hold" if cut == "hold" else "parts",
        ),
    )


def _members(items: list[PlanItem], prefix: str) -> dict[str, set[str]]:
    found: dict[str, set[str]] = defaultdict(set)
    for item in items:
        for unit in item.units:
            if unit.startswith(prefix):
                found[unit].add(item.key)
    return found


@pytest.mark.parametrize("cut", ["hold", "parts"])
def test_a_large_component_linked_through_a_mixed_folder_is_split_along_whole_albums(
    cut: str,
) -> None:
    items, affinity = _component()
    assert len(items) > 3_000
    assert len(components(items)) == 1  # the mixed folder's compilations link every album

    plan = _plan(items, affinity, cut)

    # Several batches of one split component, nothing set aside.
    assert plan.oversized == ()
    assert len(plan.split) == 1 and plan.split[0].item_count == len(items)
    assert len(plan.batches) > 1
    assert all(batch.split_component == 0 for batch in plan.batches)
    assert all(batch.weight <= MAX_FILES and batch.groups <= MAX_GROUPS for batch in plan.batches)
    # Every file in exactly one batch.
    batch_of: dict[str, int] = {}
    for batch in plan.batches:
        for key in batch.items:
            assert key not in batch_of
            batch_of[key] = batch.index
    assert set(batch_of) == {item.key for item in items}
    # No album is ever split.
    for album, keys in _members(items, "album:").items():
        assert len({batch_of[key] for key in keys}) == 1, album
    # An album's two copies (Main Library and the iPod backup) stay together.
    for album in range(150):
        filed = rf"M:\Music\Main Library\Artist {album:03d}\Album {album:03d}\00.mp3"
        backup = rf"M:\Music\Device Copies\Artist {album:03d}\Album {album:03d}\00.mp3"
        assert batch_of[filed] == batch_of[backup]
    # Every duplicate group is planned exactly once: whole in one batch, or reported as
    # spanning batches (refused with its files held, or planned in parts) - never both, never
    # neither.
    held = {key for batch in plan.batches for key in batch.held}
    cut_by_unit = {link.unit: link for link in plan.cut}
    assert len(cut_by_unit) == len(plan.cut)
    whole = 0
    for group, keys in _members(items, "cluster:").items():
        batches = {batch_of[key] for key in keys}
        link = cut_by_unit.get(group)
        if link is None:
            assert len(batches) == 1, group
            assert not keys & held
            whole += 1
        else:
            assert len(batches) > 1 or link.reason == "group_albums_exceed_batch"
            assert set(link.items) == keys
            assert set(link.batches) == batches
            assert link.reason in CUT_REASONS
            if cut == "hold":
                assert link.held and keys <= held
            else:
                assert not link.held
    assert whole + len(plan.cut) == len(_members(items, "cluster:"))
    assert whole > len(plan.cut)  # most groups are kept whole
    if cut == "parts":
        assert held == set()
    else:
        assert held == {key for link in plan.cut for key in link.items}
    assert plan.split[0].cut_links == len(plan.cut)
    assert plan.split[0].held_items == len(held)


def test_the_split_is_deterministic() -> None:
    items, affinity = _component(seed=11)
    first = _plan(items, affinity, "hold")
    shuffled = list(items)
    random.Random(5).shuffle(shuffled)
    second = _plan(shuffled, affinity, "hold")
    assert [batch.items for batch in first.batches] == [batch.items for batch in second.batches]
    assert [link.unit for link in first.cut] == [link.unit for link in second.cut]


def test_without_a_split_policy_the_component_is_set_aside_as_before() -> None:
    items, _affinity = _component(albums=60, compilations=20, loose=50)
    plan = plan_batches(
        items,
        max_weight=MAX_FILES,
        hard_max_weight=MAX_FILES,
        max_groups=MAX_GROUPS,
        hard_max_groups=MAX_GROUPS,
    )
    assert plan.batches == () and plan.split == () and plan.cut == ()
    assert [component.code for component in plan.oversized] == ["component_too_large"]
    document = plan.oversized[0].document()
    assert document["item_count"] == len(items) and document["message"]


def test_an_album_larger_than_one_batch_is_reported_and_the_rest_planned() -> None:
    def album(name: str, clusters: range) -> list[PlanItem]:
        return [
            PlanItem(key=rf"M:\{name}\{index:04d}.mp3", units=(f"album:{name}", f"cluster:{index}"))
            for index in clusters
        ]

    # A 40-track album (larger than a batch of 30) linked to two 10-track albums.
    items = [*album("Big", range(40)), *album("Small", range(10)), *album("Other", range(10, 20))]
    plan = plan_batches(
        items,
        max_weight=30,
        hard_max_weight=30,
        split=SplitPolicy(atomic=lambda unit: unit.startswith("album:")),
    )
    assert [component.code for component in plan.oversized] == ["album_too_large"]
    assert plan.oversized[0].weight == 40 and plan.oversized[0].document()["message"]
    assert [sorted(batch.items) for batch in plan.batches] == [
        sorted(item.key for item in items[40:])
    ]
    # The groups shared with the album not planned are reported, their planned copies held.
    assert {link.unit for link in plan.cut} == {f"cluster:{index}" for index in range(20)}
    assert {link.reason for link in plan.cut} == {"group_albums_exceed_batch"}
    assert set(plan.batches[0].held) == {item.key for item in items[40:]}


def test_a_batch_whose_preview_finds_more_groups_splits_again_along_its_albums() -> None:
    items, affinity = _component(albums=80, compilations=27, loose=100)
    policy = SplitPolicy(
        atomic=lambda unit: unit.startswith("album:"), affinity=affinity, cut="hold"
    )
    plan = _plan(items, affinity, "hold")
    batch = max(plan.batches, key=lambda found: len(found.items))
    by_key = {item.key: item for item in items}
    found = resplit_batch(
        batch,
        by_key,
        policy,
        max_weight=MAX_FILES,
        hard_max_weight=MAX_FILES,
        max_groups=max(1, batch.groups // 2),
    )
    assert found is not None
    parts, cut = found
    assert len(parts) >= 2
    assert sorted(key for part in parts for key in part.items) == sorted(batch.items)
    assert set(batch.held) <= {key for part in parts for key in part.held}
    for _album, keys in _members([by_key[key] for key in batch.items], "album:").items():
        assert len({index for index, part in enumerate(parts) if keys & set(part.items)}) == 1
    assert all(link.batches == (batch.index,) and link.held for link in cut)
