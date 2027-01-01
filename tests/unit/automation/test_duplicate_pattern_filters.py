"""Saved duplicate filters read comparisons without scanning media."""

from __future__ import annotations

from pathlib import Path

from beatneat.automation.duplicate_pattern_snapshot import (
    ComparisonIndex,
    pattern_page,
    write_line,
)


def test_saved_duplicate_filters_find_words_and_keep_the_full_count(tmp_path: Path) -> None:
    snapshot = tmp_path / "comparison.jsonl"
    cases = (
        ("first", "bitrate", "Blue Shore", "The Skylarks", False, 2),
        ("second", "bitrate", "Morning Light", "The Skylarks", True, 6),
        ("third", "folder_fit", "Blue Harbour", "Winter Quartet", True, 3),
        ("fourth", "bitrate", "Amber Ridge", "North Quay", True, 3),
    )
    with snapshot.open("w+b") as stream:
        index = ComparisonIndex(stream, "generation")
        for group, pattern, title, artist, lossless, copies in cases:
            item = {
                "kind": "group",
                "group_id": group,
                "pattern": pattern,
                "members": [
                    {"title": title, "artist": artist, "lossless": lossless} for _ in range(copies)
                ],
            }
            index.add(pattern, item)
            write_line(stream, item)
        index.finish(
            summary={
                "patterns": [{"id": "bitrate", "groups": 3}, {"id": "folder_fit", "groups": 1}]
            },
            clusters=4,
            inventory=14,
            compared_at="2026-11-26T04:00:00",
        )

    words = pattern_page(
        snapshot, generation="generation", pattern=None, limit=1, offset=0, search="  BLue  "
    )
    assert words["matching"] == 2 and words["next_offset"] == 1
    from beatneat.db.plex_facts import PlexMarkedGroups

    for search, subsets in [
        ("blue", ()),
        ("", ("lossless",)),
        ("", ("many_copies",)),
        ("", ("skipped",)),
        ("", ("plex",)),
        ("", ("removable",)),
        ("", ("kept",)),
        ("blue", ("lossless",)),
    ]:

        def opened(
            pattern: str | None,
            *,
            skipped: bool = False,
            search: str = search,
            subsets: tuple[str, ...] = subsets,
        ) -> dict:
            return pattern_page(
                snapshot,
                generation="generation",
                pattern=pattern,
                limit=1,
                offset=0,
                search=search,
                subsets=(*subsets, "skipped") if skipped else subsets,
                skipped_groups=("first", "third"),
                plex=PlexMarkedGroups(words["comparison_id"], group_ids=frozenset({"second"})),
            )

        page = opened("bitrate")
        patterns = page["summary"]["patterns"]
        assert [entry["groups"] for entry in patterns] == [3, 1]
        assert sum(entry["matching_groups"] for entry in patterns) == opened(None)["matching"]
        for entry in patterns:
            assert entry["matching_groups"] == opened(entry["id"])["matching"]
        assert page["matching_skipped"] == opened("bitrate", skipped=True)["matching"]
    assert [item["group_id"] for item in words["items"]] == ["first"]
    next_page = pattern_page(
        snapshot, generation="generation", pattern=None, limit=1, offset=1, search="blue"
    )
    assert [item["group_id"] for item in next_page["items"]] == ["third"]
    assert next_page["next_offset"] is None

    selected = pattern_page(
        snapshot,
        generation="generation",
        pattern="bitrate",
        limit=20,
        offset=0,
        search="light skyl",
        subsets=("lossless", "many_copies", "skipped"),
        skipped_groups=("third", "second"),
    )
    assert selected["matching"] == 1
    assert [item["group_id"] for item in selected["items"]] == ["second"]
    assert selected["summary_scope"] == "library"
    assert selected["read_only"] is True
    assert selected["comparison_id"] == words["comparison_id"]


def test_filters_remain_available_on_legacy_comparisons(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.jsonl"
    with snapshot.open("w+b") as stream:
        index = ComparisonIndex(stream, "generation")
        index.add("bitrate")
        write_line(
            stream,
            {
                "kind": "group",
                "group_id": "legacy",
                "pattern": "bitrate",
                "members": [{"title": "Old comparison", "artist": "Kept artist", "lossless": True}],
            },
        )
        index.finish(summary={}, clusters=1, inventory=2, compared_at="2026-11-25T12:00:00")

    before = snapshot.read_bytes()
    first = pattern_page(
        snapshot,
        generation="generation",
        pattern=None,
        limit=10,
        offset=0,
        search="artist",
        subsets=("lossless",),
    )
    second = pattern_page(
        snapshot, generation="generation", pattern=None, limit=10, offset=0, search="old"
    )
    assert first["comparison_id"] and first["comparison_id"] == second["comparison_id"]
    assert first["matching"] == second["matching"] == 1
    assert snapshot.read_bytes() == before


def test_nothing_to_remove_filter_applies_before_paging(tmp_path: Path) -> None:
    snapshot = tmp_path / "comparison.jsonl"
    with snapshot.open("w+b") as stream:
        index = ComparisonIndex(stream, "generation")
        for n in range(5):
            item = {
                "kind": "group",
                "group_id": str(n),
                "pattern": "bitrate",
                "members": [{"title": "Glow"}],
                "removable": n % 2 == 1,
            }
            index.add("bitrate", item)
            write_line(stream, item)
        index.finish(summary={}, clusters=5, inventory=10, compared_at="2026-11-26T04:00:00")
    for subset, total, expected in (("removable", 2, "3"), ("kept", 3, "2")):
        page = pattern_page(
            snapshot,
            generation="generation",
            pattern=None,
            limit=1,
            offset=1,
            search="glow",
            subsets=(subset,),
        )
        assert page["matching"] == total
        assert page["items"][0]["group_id"] == expected


def test_http_accepts_the_entire_saved_filter_set() -> None:
    from beatneat.automation.api import DuplicateCopiesAuditRequest

    for mode in ("kept", "removable"):
        subsets = ["lossless", "many_copies", "skipped", "plex", mode]
        request = DuplicateCopiesAuditRequest.model_validate(
            {"patterns": "saved", "subsets": subsets}
        )
        assert request.subsets == subsets
