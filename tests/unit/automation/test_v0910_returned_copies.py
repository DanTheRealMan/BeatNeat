"""0.9.10: two removals in a row, taken back in two steps: every song has its own stars again.

``removed`` gives its rating, plays and tags to ``kept``, and ``kept`` gives everything to a third
copy. Plex drops both. Whichever comes back first, no value may be there twice, and the Undo of the
last restore gives the kept copy back what it had. The stand-in for Plex forgets songs that are
gone, like a server that empties its trash.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0798a_duplicate_user_data import Mapper, _Library, _mp3
from tests.unit.automation.test_v0910_restore_undo_review import _remove_all, _removed_ids
from tests.unit.automation.test_v0910_restored_songs_plex import (  # noqa: F401
    OWN,
    ReadingPlex,
    _operation,
    _plex,
    library,
    whole_library,
)

from beatneat.automation import restored_songs_plex

NOTHING: dict[str, Any] = {"rating": None, "plays": 0, "tags": {}}


def _values(library: _Library, path: Path) -> dict[str, Any]:  # noqa: F811
    return {name: value for name, value in _plex(library).item(path).items() if name != "key"}


def _twice(
    library: _Library,  # noqa: F811
    *,
    collection: list[str] | None = None,
) -> tuple[Path, str, str]:
    """The third copy, and the removals of ``removed`` and of ``kept``."""

    service, plex = library.service, _plex(library)
    first = library.remove()
    expected = (
        OWN if collection is None else {**OWN, "tags": {**OWN["tags"], "collection": collection}}
    )
    assert _values(library, library.kept) == expected
    third = _mp3(library.music / "Main Library" / "Archive" / "High Hopes.mp3")
    service.scan(selected_files=[third])
    plex.add_track("106", Mapper(library.music).to_plex(third))
    service.update_settings(
        {
            "duplicate_copies_location_priority": [
                str(library.music / "Main Library" / "Archive"),
                "*",
            ]
        }
    )
    (second,) = _removed_ids(_remove_all(library, [third, library.kept]))
    plex.read()
    assert _values(library, third) == expected
    return third, _operation(first), second


def _back(library: _Library, operation: str) -> dict[str, Any]:  # noqa: F811
    preview = library.service.preview_recovery_restore(operation_ids=[operation])
    return library.service.execute_recovery_restore(
        operation_ids=[operation], confirmation_id=str(preview["confirmation_id"])
    )


def _undo(library: _Library, restored: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    run = str(restored["restore_run_id"])
    preview = library.service.preview_recovery_restore_undo(restore_run_id=run)
    assert preview["confirmation_id"], preview["refused"]
    return library.service.execute_recovery_restore_undo(
        restore_run_id=run, confirmation_id=str(preview["confirmation_id"])
    )


def _follow(library: _Library) -> None:  # noqa: F811
    """Plex reads the folders, and the program goes on with what waits."""

    plex = _plex(library)
    plex.busy = False
    plex.read()
    songs = library.service._restored_songs()
    assert songs.work(restored_songs_plex._Follower(songs, first=False)) is False


def _all_as_first(library: _Library, third: Path) -> None:  # noqa: F811
    assert _values(library, library.removed) == OWN
    assert _values(library, library.kept) == NOTHING
    assert _values(library, third) == NOTHING


@pytest.mark.parametrize("order", ["kept_first", "removed_first"])
def test_two_steps_back_leave_no_value_twice(library: _Library, order: str) -> None:  # noqa: F811
    third, removed, kept = _twice(library)
    steps = [kept, removed] if order == "kept_first" else [removed, kept]
    _back(library, steps[0])
    stays = library.kept if order == "kept_first" else third
    before = _values(library, stays)
    restored = _back(library, steps[1])

    _all_as_first(library, third)
    result = _undo(library, restored)
    assert result["status"] == "completed" and result["problems"] == []
    left = library.removed if order == "kept_first" else library.kept
    assert not left.exists()
    assert _values(library, stays) == before == OWN
    # And the same step once more.
    _back(library, str(result["undo"]["operation_ids"][0]))
    _all_as_first(library, third)


def test_the_return_does_not_take_the_kept_copys_own_tags(
    library: _Library,  # noqa: F811
) -> None:
    plex = _plex(library)
    plex.set_user("101", collection=["Mine"], locked=["collection"])
    _third, removed, kept = _twice(library, collection=["Mine", "Road Trip"])
    _back(library, kept)
    _back(library, removed)

    # The new item's collection was written as one field. The carry may not
    # remove that whole field, but the separate label and mood can go back.
    assert _values(library, library.kept)["tags"] == {"collection": ["Mine", "Road Trip"]}
    assert _values(library, library.removed) == OWN


def test_values_that_still_wait_for_plex_go_only_to_their_own_song(
    library: _Library,  # noqa: F811
) -> None:
    third, removed, kept = _twice(library)
    _plex(library).busy = True
    _back(library, kept)
    restored = _back(library, removed)

    _follow(library)

    _all_as_first(library, third)
    assert _undo(library, restored)["problems"] == []
    assert _values(library, library.kept) == OWN


def test_the_undo_waits_until_plex_shows_the_kept_copy(library: _Library) -> None:  # noqa: F811
    _third, removed, kept = _twice(library)
    _plex(library).busy = True
    _back(library, kept)
    run = str(_back(library, removed)["restore_run_id"])

    preview = library.service.preview_recovery_restore_undo(restore_run_id=run)

    assert [item["code"] for item in preview["refused"]] == ["plex_not_readable"]
    assert library.removed.exists()


def test_the_kept_copys_own_and_newer_values_stay(library: _Library) -> None:  # noqa: F811
    plex = _plex(library)
    plex.set_user("101", viewCount=3)
    service = library.service
    first = library.remove()
    third = _mp3(library.music / "Main Library" / "Archive" / "High Hopes.mp3")
    service.scan(selected_files=[third])
    plex.add_track("106", Mapper(library.music).to_plex(third))
    service.update_settings(
        {
            "duplicate_copies_location_priority": [
                str(library.music / "Main Library" / "Archive"),
                "*",
            ]
        }
    )
    (second,) = _removed_ids(_remove_all(library, [third, library.kept]))
    plex.read()
    _back(library, second)
    before = plex.item(library.kept)
    assert before["plays"] == 10
    # Somebody plays it twice and gives it another rating.
    plex.set_user(before["key"], viewCount=12, userRating=4.0)

    _back(library, _operation(first))

    assert _values(library, library.kept) == {"rating": 4.0, "plays": 5, "tags": {}}
    assert _values(library, library.removed) == OWN


def test_a_copy_that_plex_knows_by_its_identity_gives_the_values_back_too(
    library: _Library,  # noqa: F811
) -> None:
    """Plex keeps the values of a matched song by its guid, so nothing was given to its new item."""

    plex = _plex(library)
    path = Mapper(library.music).to_plex(library.kept)
    guid = str(plex.tracks["101"]["guid"])
    if not guid.startswith("plex://"):
        guid = "plex://track/kept"
        plex.tracks["101"]["guid"] = guid
    third, removed, kept = _twice(library)
    plex.guids[path] = guid
    plex.known[path] = {"userRating": 8.0, "viewCount": 7}
    _back(library, kept)
    assert _values(library, library.kept) == OWN

    _back(library, removed)

    now = _values(library, library.kept)
    assert (now["rating"], now["plays"]) == (None, 0)
    assert _values(library, library.removed) == OWN and _values(library, third) == NOTHING
