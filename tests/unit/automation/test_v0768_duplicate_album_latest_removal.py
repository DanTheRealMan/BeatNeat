"""0.7.68: the broken-albums audit judges each position by its latest removal.

Example on 0.7.67: ``library.duplicates.albums.audit`` over all runs listed 9 albums as
``broken``, such as "Shared Archive\\The Police - Studio Discography - 320 kbps\\The Police -
Synchronicity (1983)". The 0.7.66 album-aware pass had removed every position of each for a whole
kept copy elsewhere (``album_vs_album``), but each track's history also held an earlier 0.7.63
per-track removal for a loose copy: those copies were restored, then removed again by the album
rule, and the audit counted the superseded removals. Synthetic MP3 libraries through the service:
the per-track run, the restore, the album rule's run; real breaks stay ``broken``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _network,
    _scan,
    library,
)
from tests.unit.automation.test_v0766_duplicate_whole_albums import TITLES, _album, _prove, _track

from beatneat.application.duplicate_album_history import removal_outcome
from beatneat.automation.service import AutomationService
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path


def _reprove(service: AutomationService, *copies: list[Path]) -> None:
    """The stored fingerprints of ``_prove`` again for records a rescan made anew."""

    with service.session_factory.begin() as session:
        for position, paths in enumerate(zip(*copies, strict=False)):
            fingerprint = session.scalar(
                select(FingerprintModel).where(
                    FingerprintModel.fingerprint_digest == f"{position:x}" * 64
                )
            )
            assert fingerprint is not None
            for path in paths:
                model = session.scalar(
                    select(InventoryRecordModel).where(
                        InventoryRecordModel.normalized_path == normalize_path(path)
                    )
                )
                assert model is not None
                model.current_fingerprint_id = fingerprint.id
                model.fingerprint_state = "ready"


def _remove(service: AutomationService, paths: list[Path]) -> dict[str, Any]:
    plan = service.preview_duplicate_copies_removal(paths=paths)
    return service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"])
    )


def _albums(music: Path) -> tuple[list[Path], list[Path], list[Path]]:
    """The Shared Archive's 128 kbps album, Main Library's 256 kbps album and better 320 kbps loose
    copies."""

    archive = _album(
        music / "Shared Archive" / "Rush" / "A Farewell To Kings", 128, numbers=range(1, 5), total=4
    )
    filed = _album(
        music / "Main Library" / "Rush" / "A Farewell To Kings", 256, numbers=range(1, 5), total=4
    )
    loose = [
        _track(music / "Assorted" / f"Rush - {title}.mp3", title=title, number=None, kbps=320)
        for title in TITLES[:4]
    ]
    return archive, filed, loose


def _history(
    service: AutomationService, music: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[Path], list[Path], list[Path], dict[str, Any], dict[str, Any]]:
    """The 0.7.63 per-track run (both albums lose every track to the loose copies), its
    restore, then the 0.7.66 album rule's run (the Shared Archive album removed whole for
    Main Library's)."""

    archive, filed, loose = _albums(music)
    _scan(service, music)
    _prove(service, archive, filed, loose)
    _network(monkeypatch)
    service.update_settings(
        {"duplicate_copies_keep_whole_albums": False, "duplicate_copies_carry_metadata": False}
    )
    per_track = _remove(service, [*archive, *filed, *loose])
    assert per_track["files_removed"] == 8 and all(path.is_file() for path in loose)
    service.restore_duplicate_copies(str(per_track["run_id"]))
    assert all(path.is_file() for path in [*archive, *filed])
    _scan(service, music)
    _reprove(service, archive, filed, loose)  # the restored records are scanned anew
    service.update_settings({"duplicate_copies_keep_whole_albums": True})
    album_rule = _remove(service, [*archive, *filed, *loose])
    assert album_rule["files_removed"] == 4
    assert not any(path.exists() for path in archive)
    assert all(path.is_file() for path in [*filed, *loose])
    return archive, filed, loose, per_track, album_rule


def test_a_restored_then_re_removed_album_is_removed_whole_over_all_runs(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    archive, filed, _loose, per_track, album_rule = _history(service, music, monkeypatch)

    audit = service.audit_duplicate_album_breaks()

    by_folder = {item["folder"]: item for item in audit["items"]}
    police = by_folder[str(archive[0].parent)]
    assert police["status"] == "removed_whole" and police["removal_outcome"] == "removed_whole"
    assert police["removed_by_album_rule"] is True
    assert police["removal_count"] == 4 and police["superseded_removal_count"] == 4
    assert police["kept_kinds"] == {"album_same": 4}
    assert police["runs"] == sorted([str(per_track["run_id"]), str(album_rule["run_id"])])
    earlier = [entry for entry in police["removals"] if entry["superseded"]]
    latest = [entry for entry in police["removals"] if not entry["superseded"]]
    assert {entry["run_id"] for entry in earlier} == {str(per_track["run_id"])}
    assert all(entry["kept_kind"] == "loose" and entry["restored"] for entry in earlier)
    assert all(not entry["restorable"] for entry in earlier)
    assert {entry["superseded_by"]["run_id"] for entry in earlier} == {str(album_rule["run_id"])}
    assert {entry["superseded_by"]["operation_id"] for entry in earlier} == {
        entry["operation_id"] for entry in latest
    }
    assert {(entry["album_rule"], entry["album_decision"]) for entry in latest} == {
        ("album_vs_album", "album_removed_whole")
    }
    assert all(entry["restorable"] and entry["superseded_by"] is None for entry in latest)
    # The other album lost its tracks to the loose copies once and is back: whole again.
    other = by_folder[str(filed[0].parent)]
    assert other["status"] == "whole_again" and other["removal_outcome"] == "broken"
    assert other["superseded_removal_count"] == 0
    summary = audit["summary"]
    assert summary["albums_removed_whole"] == 1 and summary["albums_still_broken"] == 0
    assert summary["albums_whole_again"] == 1
    assert summary["removals_superseded"] == 4
    assert summary["removals_removing_whole"] == 4
    # Only the whole-again album's (latest) removals were breaking ones; none is still out.
    assert summary["removals_breaking"] == 4 and summary["by_kept_kind"]["loose"] == 4
    assert summary["removals_still_out"] == 0 and audit["next_action"] is None


def test_the_latest_removal_decides_whatever_runs_are_named(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    archive, _organized, _loose, per_track, album_rule = _history(service, music, monkeypatch)

    early = service.audit_duplicate_album_breaks(run_ids=[str(per_track["run_id"])])
    police = next(item for item in early["items"] if item["folder"] == str(archive[0].parent))
    # The later run's removals are listed (they decide), though that run was not named.
    assert police["status"] == "removed_whole"
    assert police["removal_count"] == 4 and police["superseded_removal_count"] == 4
    later = [entry for entry in police["removals"] if not entry["superseded"]]
    assert all(entry["outside_selected_runs"] for entry in later)
    assert {entry["run_id"] for entry in later} == {str(album_rule["run_id"])}
    assert early["summary"]["albums_still_broken"] == 0

    late = service.audit_duplicate_album_breaks(run_ids=[str(album_rule["run_id"])])
    (only,) = late["items"]
    assert only["status"] == "removed_whole" and only["superseded_removal_count"] == 0
    assert not any(entry["outside_selected_runs"] for entry in only["removals"])


def test_a_real_break_stays_broken_after_a_restore_and_a_second_per_track_removal(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    archive, filed, loose = _albums(music)
    _scan(service, music)
    _prove(service, archive, filed, loose)
    _network(monkeypatch)
    service.update_settings(
        {"duplicate_copies_keep_whole_albums": False, "duplicate_copies_carry_metadata": False}
    )
    first = _remove(service, [*archive, *loose])
    service.restore_duplicate_copies(str(first["run_id"]))
    _scan(service, music)
    _reprove(service, archive, filed, loose)
    second = _remove(service, [*archive, *loose])
    assert second["files_removed"] == 4 and not any(path.exists() for path in archive)

    audit = service.audit_duplicate_album_breaks()

    police = next(item for item in audit["items"] if item["folder"] == str(archive[0].parent))
    # The latest removals went to loose copies: a real break.
    assert police["status"] == "broken" and police["removal_outcome"] == "broken"
    assert police["removal_count"] == 4 and police["superseded_removal_count"] == 4
    assert police["kept_kinds"] == {"loose": 4}
    assert audit["summary"]["albums_still_broken"] == 1
    assert audit["summary"]["removals_still_out"] == 4
    assert audit["next_action"] == "duplicates.restore"
    restorable = [entry for entry in police["removals"] if entry["restorable"]]
    assert {entry["run_id"] for entry in restorable} == {str(second["run_id"])}


def test_the_outcome_counts_only_latest_removals() -> None:
    """The pure rule: an earlier loose removal no longer breaks a whole-album removal."""

    earlier = {"album_decision": None, "kept_kind": "loose", "superseded": True}
    whole = {"album_decision": "album_removed_whole", "kept_kind": "album_same"}
    assert removal_outcome(positions=2, positions_removed=2, removals=[earlier, whole]) == "broken"
    current = [entry for entry in (earlier, whole, whole) if not entry.get("superseded")]
    assert removal_outcome(positions=2, positions_removed=2, removals=current) == "removed_whole"


def test_the_interfaces_describe_the_latest_removal(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    from beatneat.automation import api, mcp_server

    service, _music = library
    catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    summary = catalog["library.duplicates.albums.audit"]["summary"]
    assert "latest removal" in summary and "removals_superseded" in summary
    assert service.audit_duplicate_album_breaks()["summary"]["removals_superseded"] == 0
    for module in (api, mcp_server):
        source = " ".join(Path(module.__file__).read_text(encoding="utf-8").split())
        assert "judged by its latest removal" in source, module.__name__
