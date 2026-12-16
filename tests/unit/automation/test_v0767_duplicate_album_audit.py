"""0.7.67: the broken-albums audit no longer counts an album removed whole as broken.

Example: the first album-aware removal run of 0.7.66 removed 462 copies, and
``library.duplicates.albums.audit`` with that run reported 39 albums ``broken``
(``albums_still_broken`` 39) although every one had every position missing: rule 2 (Retain full
albums, ``duplicate_copies_keep_whole_albums``) had removed the losing whole album whole, as
intended.

An album the removals took whole (every track removed by the album rule's whole-album decision,
or for a copy in a whole album) is ``removed_whole``; ``broken`` is a real break (some tracks gone
while others remain: the 0.7.61-0.7.63 per-track splits; or tracks removed for loose copies);
``whole_again`` when every removed track is back. Synthetic MP3 libraries through the service.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _network,
    _scan,
    library,
)
from tests.unit.automation.test_v0766_duplicate_whole_albums import (
    TITLES,
    _album,
    _prove,
    _rush,
    _track,
)

from beatneat.application.duplicate_album_history import (
    STATUS_LABELS,
    album_status,
    removal_outcome,
)
from beatneat.automation.service import AutomationService

NO_KINDS = {"loose": 0, "album_same": 0, "album_other": 0, "unknown": 0}


def _remove(service: AutomationService, paths: list[Path]) -> dict[str, Any]:
    plan = service.preview_duplicate_copies_removal(paths=paths)
    return service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"])
    )


def _per_track(service: AutomationService) -> None:
    """The 0.7.61-0.7.63 per-track rule (the setting off), without tag carries."""

    service.update_settings(
        {"duplicate_copies_keep_whole_albums": False, "duplicate_copies_carry_metadata": False}
    )


def _full_duplicate(music: Path) -> tuple[list[Path], list[Path]]:
    filed = _album(music / "Main Library" / "My Music" / "Rush" / "A Farewell To Kings")
    archive = music / "Shared Archive" / "Rush" / "A Farewell To Kings"
    archive.mkdir(parents=True)
    return filed, [Path(shutil.copy2(path, archive / path.name)) for path in filed]


def test_an_album_the_album_rule_removed_whole_is_removed_whole_not_broken(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    filed, copies = _full_duplicate(music)
    _scan(service, music)
    _network(monkeypatch)
    run = _remove(service, [*filed, *copies])
    assert run["files_removed"] == 6 and not any(path.exists() for path in copies)

    audit = service.audit_duplicate_album_breaks(run_ids=[str(run["run_id"])])

    (item,) = audit["items"]
    assert item["folder"] == str(copies[0].parent) and item["whole"] is True
    assert item["status"] == "removed_whole" and item["removal_outcome"] == "removed_whole"
    assert item["status_label"] == STATUS_LABELS["removed_whole"]
    assert item["removed_by_album_rule"] is True
    every_track = [[1, track] for track in range(1, 7)]
    assert item["positions_missing_now"] == every_track == item["positions_broken"]
    assert {
        (entry["album_rule"], entry["album_decision"], entry["kept_kind"])
        for entry in item["removals"]
    } == {("album_vs_album", "album_removed_whole", "album_same")}
    # Still restorable one by one, but nothing is broken, so no restore is suggested.
    assert all(entry["restorable"] for entry in item["removals"])
    assert audit["next_action"] is None
    summary = audit["summary"]
    assert summary["albums_listed"] == 1 and summary["albums_removed_whole"] == 1
    assert summary["albums_broken"] == 0 and summary["albums_still_broken"] == 0
    assert summary["albums_whole_again"] == 0
    assert summary["removals_breaking"] == 0 and summary["by_kept_kind"] == NO_KINDS
    assert summary["removals_removing_whole"] == 6 and summary["removals_still_out"] == 0
    assert audit["status_labels"] == dict(STATUS_LABELS)

    # Restored: whole again, and still never counted as broken.
    service.restore_duplicate_copies(str(run["run_id"]))
    again = service.audit_duplicate_album_breaks(run_ids=[str(run["run_id"])])
    (back,) = again["items"]
    assert back["status"] == "whole_again" and back["removal_outcome"] == "removed_whole"
    assert again["summary"]["albums_whole_again"] == 1
    assert again["summary"]["albums_broken"] == again["summary"]["albums_removed_whole"] == 0


def test_an_album_removed_whole_then_partly_restored_is_broken_now(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    filed, copies = _full_duplicate(music)
    _scan(service, music)
    _network(monkeypatch)
    run = _remove(service, [*filed, *copies])
    (item,) = service.audit_duplicate_album_breaks()["items"]
    first, second = item["removals"][:2]

    for entry in (first, second):
        service.restore_duplicate(str(entry["operation_id"]))
    audit = service.audit_duplicate_album_breaks(run_ids=[str(run["run_id"])])

    (now,) = audit["items"]
    assert now["removal_outcome"] == "removed_whole" and now["status"] == "broken"
    assert len(now["positions_missing_now"]) == 4
    assert audit["summary"]["albums_broken"] == audit["summary"]["albums_still_broken"] == 1
    assert audit["summary"]["albums_removed_whole"] == 0
    assert audit["summary"]["removals_still_out"] == 4
    assert audit["next_action"] == "duplicates.restore"


def test_a_per_track_split_is_broken_and_restored_is_whole_again(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    _per_track(service)
    filed, archive = _rush(music)
    _scan(service, music)
    _prove(service, filed, archive)
    _network(monkeypatch)
    # The 0.7.63 per-track rule splits both Rush albums: tracks 1, 2, 3, 5 and 6 leave
    # Main Library's copy and track 4 leaves the Shared Archive's.
    run = _remove(service, [*filed, *archive])
    assert run["files_removed"] == 6
    service.update_settings({"duplicate_copies_keep_whole_albums": True})

    audit = service.audit_duplicate_album_breaks(run_ids=[str(run["run_id"])])

    assert [item["status"] for item in audit["items"]] == ["broken", "broken"]
    assert {item["removal_outcome"] for item in audit["items"]} == {"broken"}
    assert not any(item["removed_by_album_rule"] for item in audit["items"])
    assert all(
        entry["album_rule"] is None and entry["album_decision"] is None
        for item in audit["items"]
        for entry in item["removals"]
    )
    summary = audit["summary"]
    assert summary["albums_broken"] == summary["albums_still_broken"] == 2
    assert summary["albums_removed_whole"] == 0 and summary["removals_removing_whole"] == 0
    assert summary["removals_breaking"] == 6 and summary["by_kept_kind"]["album_same"] == 6
    assert summary["removals_still_out"] == 6
    assert audit["next_action"] == "duplicates.restore"

    service.restore_duplicate_copies(str(run["run_id"]))
    again = service.audit_duplicate_album_breaks(run_ids=[str(run["run_id"])])

    assert [item["status"] for item in again["items"]] == ["whole_again", "whole_again"]
    assert again["summary"]["albums_whole_again"] == 2
    # Still albums a removal broke, none broken now.
    assert again["summary"]["albums_broken"] == 2
    assert again["summary"]["albums_still_broken"] == 0
    assert again["summary"]["removals_still_out"] == 0 and again["next_action"] is None


def test_per_track_removals_of_every_track_for_a_whole_album_are_removed_whole(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    _per_track(service)
    filed = _album(music / "Main Library" / "Rush" / "A Farewell To Kings", 128)
    archive = _album(music / "Shared Archive" / "Rush" / "A Farewell To Kings", 320)
    _scan(service, music)
    _prove(service, filed, archive)
    _network(monkeypatch)
    # The Shared Archive copy is better at every track, so even per track Main Library's album goes
    # whole.
    run = _remove(service, [*filed, *archive])
    assert run["files_removed"] == 6 and all(path.is_file() for path in archive)

    audit = service.audit_duplicate_album_breaks()

    (item,) = audit["items"]
    assert item["folder"] == str(filed[0].parent)
    assert item["status"] == "removed_whole" and item["removed_by_album_rule"] is False
    assert item["kept_kinds"] == {"album_same": 6}
    assert audit["summary"]["albums_removed_whole"] == 1
    assert audit["summary"]["albums_broken"] == audit["summary"]["albums_still_broken"] == 0


def test_every_track_removed_for_loose_copies_is_broken(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    _per_track(service)
    album = _album(
        music / "Main Library" / "Rush" / "A Farewell To Kings", numbers=range(1, 5), total=4
    )
    loose = [
        _track(music / "Assorted" / f"Rush - {title}.mp3", title=title, number=None, kbps=320)
        for title in TITLES[:4]
    ]
    _scan(service, music)
    _prove(service, album, loose)
    _network(monkeypatch)
    run = _remove(service, [*album, *loose])
    assert run["files_removed"] == 4 and not any(path.exists() for path in album)

    audit = service.audit_duplicate_album_breaks()

    (item,) = audit["items"]
    assert item["positions_missing_now"] == [[1, track] for track in range(1, 5)]
    assert item["status"] == "broken" and item["removal_outcome"] == "broken"
    assert item["kept_kinds"] == {"loose": 4}
    summary = audit["summary"]
    assert summary["albums_still_broken"] == summary["albums_broken"] == 1
    assert summary["albums_removed_whole"] == 0 and summary["by_kept_kind"]["loose"] == 4


def test_the_outcome_and_status_rules() -> None:
    whole = {"album_decision": "album_removed_whole", "kept_kind": "album_same"}
    per_track_album = {"album_decision": None, "kept_kind": "album_other"}
    loose = {"album_decision": None, "kept_kind": "loose"}
    unknown = {"album_decision": None, "kept_kind": "unknown"}
    ruled_unknown = {"album_decision": "album_removed_whole", "kept_kind": "unknown"}

    assert removal_outcome(positions=6, positions_removed=6, removals=[whole] * 6) == (
        "removed_whole"
    )
    assert removal_outcome(positions=6, positions_removed=6, removals=[per_track_album] * 6) == (
        "removed_whole"
    )
    # The album rule's decision stands even when the kept copy has left the inventory since.
    assert removal_outcome(positions=2, positions_removed=2, removals=[ruled_unknown] * 2) == (
        "removed_whole"
    )
    # Some positions remained: a split, however it was decided.
    assert removal_outcome(positions=6, positions_removed=5, removals=[whole] * 5) == "broken"
    # A track went to a loose copy, or to a copy that cannot be shown to be in a whole album.
    assert removal_outcome(positions=2, positions_removed=2, removals=[whole, loose]) == "broken"
    assert removal_outcome(positions=2, positions_removed=2, removals=[whole, unknown]) == "broken"
    assert removal_outcome(positions=2, positions_removed=2, removals=[]) == "broken"

    assert album_status(outcome="removed_whole", positions=6, positions_missing_now=6) == (
        "removed_whole"
    )
    assert album_status(outcome="removed_whole", positions=6, positions_missing_now=0) == (
        "whole_again"
    )
    assert album_status(outcome="removed_whole", positions=6, positions_missing_now=4) == "broken"
    assert album_status(outcome="broken", positions=6, positions_missing_now=6) == "broken"
    assert album_status(outcome="broken", positions=6, positions_missing_now=1) == "broken"
    assert album_status(outcome="broken", positions=6, positions_missing_now=0) == "whole_again"


def test_the_catalog_names_the_removed_whole_status(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, _music = library
    catalog = {item["name"]: item for item in service.capabilities()["operations"]}

    summary = catalog["library.duplicates.albums.audit"]["summary"]
    assert "removed_whole" in summary and "albums_removed_whole" in summary
    empty = service.audit_duplicate_album_breaks()["summary"]
    assert empty["albums_listed"] == empty["albums_removed_whole"] == 0
