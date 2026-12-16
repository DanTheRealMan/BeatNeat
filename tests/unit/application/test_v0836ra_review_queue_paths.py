"""Part RA (0.8.36): a Review row's path change kind for many rows at once.

``review_item_path_change_kind`` found the row's library root with ``Path.is_relative_to`` for
each root (a ``Path`` per parent of the file per root: 58 s of a 79 s queue index on
production's 81,000 rows and 11 roots); it compares case-normalized texts now. The answers are
the ones the ``Path`` comparisons gave, for every naming setting.
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest

from beatneat.application import review_queue_paths
from beatneat.application.review_queue_paths import (
    _library_root_of,
    path_change_kinds,
    review_item_path_change_kind,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.identification import ReviewQueueItem


def _reference_root(source: Path, roots: tuple[Path, ...]) -> tuple[Path, PureWindowsPath] | None:
    """Before 0.8.36: the deepest root ``source.is_relative_to``, and the path below it."""

    containing = tuple(root for root in roots if source.is_relative_to(root))
    if not containing:
        return None
    root = max(containing, key=lambda path: len(path.parts))
    return root, PureWindowsPath(*source.relative_to(root).parts)


def _item(path: Path, index: int, **changes: object) -> ReviewQueueItem:
    item = ReviewQueueItem(
        inventory_record_id=index + 1,
        path=str(path),
        current_title=f"Old {index}",
        current_artist="Old Artist",
        current_album="Old Album",
        current_album_artist=None,
        current_track_number=index % 12 + 1,
        current_track_total=12,
        current_disc_number=1 if index % 4 else None,
        current_disc_total=2 if index % 8 == 1 else None,
        top_candidate_id=f"candidate-{index}",
        proposed_title=f"Title {index}",
        proposed_artist=f"Artist {index % 5}",
        proposed_album=f"Album {index % 3}",
        confidence_score=0.9,
        candidate_count=1,
        review_state="required",
        provider="Synthetic",
        reason="Synthetic evidence",
    )
    return replace(item, **changes) if changes else item


def _library(tmp_path: Path) -> tuple[tuple[Path, ...], list[ReviewQueueItem]]:
    music = tmp_path / "Music"
    roots = (
        music,
        music / "Main Library" / "Band" / "Boots" / "show-2009",
        music / "Unfiled",
    )
    paths = [
        music / "Artist 1" / "Album" / "01 - Song.mp3",
        music / "Main Library" / "Band" / "Boots" / "show-2009" / "d1t01.flac",
        music / "Main Library" / "Band" / "Boots" / "show-2009-extra" / "d1t02.mp3",
        music / "Unfiled" / "loose.mp3",
        music / "Unfiled" / ".hidden.mp3",
        music / "Artist 1" / "Album" / ("Very long name " * 18 + ".mp3"),
        tmp_path / "Elsewhere" / "outside.mp3",
        music / "Artist 1" / "Album" / "Title 7 - Artist 2.mp3",
    ]
    items = [_item(path, index) for index, path in enumerate(paths)]
    # The proposal equals the current name: no change.
    items.append(
        _item(music / "Artist 0" / "Album 0" / "01 - Title 9.mp3", 9, proposed_artist="Artist 0")
    )
    return roots, items


def test_the_library_root_is_the_one_path_comparisons_find(tmp_path: Path) -> None:
    roots, items = _library(tmp_path)
    shuffled = (roots[2], roots[0], roots[1])
    for item in items:
        source = Path(item.path).absolute()
        assert _library_root_of(source, roots) == _reference_root(source, roots)
        assert _library_root_of(source, shuffled) == _reference_root(source, shuffled)
    root = roots[0]
    assert _library_root_of(root, roots) == (root, PureWindowsPath())
    if os.name == "nt":
        # Path equality ignores case on Windows, and so does the root found.
        upper = Path(str(items[0].path).upper())
        assert _library_root_of(upper, roots) == _reference_root(upper, roots)


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"naming_template": "{album_artist}/{album}/{track:02} {title}"},
        {"naming_template": "{artist} - {title}", "include_disc_when_single": True},
        {"path_update_mode": "keep_current"},
        {"path_update_mode": "keep_current", "over_long_paths": "shorten"},
        {"filename_max_characters": 40},
    ],
)
def test_every_row_kind_is_the_one_the_path_comparisons_gave(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changes: dict[str, object]
) -> None:
    roots, items = _library(tmp_path)
    settings = UserSettings().model_copy(update=changes)
    found = [
        review_item_path_change_kind(item, settings=settings, available_roots=roots)
        for item in items
    ]
    # The same function with the root found by ``Path.is_relative_to`` (before 0.8.36).
    monkeypatch.setattr(review_queue_paths, "_library_root_of", _reference_root)
    expected = [
        review_item_path_change_kind(item, settings=settings, available_roots=roots)
        for item in items
    ]
    assert found == expected
    assert path_change_kinds(items, settings=settings, roots=roots, processes=1) == expected
    if not changes:
        assert {"rename", "move"} & set(found)


def test_queue_rows_of_a_few_tracks_are_the_queue_projection(tmp_path: Path) -> None:
    from tests.ui.test_main_window import _seed_review_candidate

    from beatneat.application.review_queue_rows import read_queue_rows
    from beatneat.db.review_repository import IdentificationReviewRepository

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = [tmp_path / f"song-{index}.mp3" for index in range(4)]
    for index, path in enumerate(paths):
        _seed_review_candidate(factory, path, title=f"Candidate {index}")
    with factory() as session:
        queue = IdentificationReviewRepository(session).list_full_queue()
        by_path = {Path(item.path): item for item in queue}
        found = read_queue_rows(
            session,
            record_ids=(by_path[paths[0]].inventory_record_id, 999_999),
            paths=(paths[2], tmp_path / "missing.mp3"),
        )
    assert {Path(item.path) for item in found.rows} == {paths[0], paths[2]}
    assert all(item == by_path[Path(item.path)] for item in found.rows)
    assert found.gone == (999_999,)


def test_worker_processes_give_the_kinds_in_the_rows_order(tmp_path: Path) -> None:
    """A large queue's kinds are worked out in worker processes, with the same answers."""

    from beatneat.application.review_queue_paths import PARALLEL_ROWS

    roots, items = _library(tmp_path)
    many = [
        replace(item, inventory_record_id=number, proposed_title=f"Title {number % 97}")
        for number, item in enumerate(items * (PARALLEL_ROWS // len(items) + 1))
    ]
    settings = UserSettings()
    expected = [
        review_item_path_change_kind(item, settings=settings, available_roots=roots)
        for item in many
    ]
    assert len(many) >= PARALLEL_ROWS
    assert path_change_kinds(many, settings=settings, roots=roots, processes=2) == expected


def test_an_in_budget_kept_path_skips_the_rename_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_check(*_args: object) -> None:
        raise AssertionError("A path within the length limit does not need a rename")

    monkeypatch.setattr(review_queue_paths, "check_kept_path", unexpected_check)
    item = _item(tmp_path / "Artist" / "Album" / "Track.mp3", 1)
    settings = UserSettings(path_update_mode="keep_current", over_long_paths="shorten")
    assert (
        review_item_path_change_kind(item, settings=settings, available_roots=(tmp_path,)) == "none"
    )
