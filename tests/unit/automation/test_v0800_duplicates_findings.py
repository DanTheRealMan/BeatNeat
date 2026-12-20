"""0.8.0 (unreleased): the duplicates findings after 0.7.99.

* The audit counted groups the removal refuses: a 300-group chunk of the report's 13,777
  ``copies`` groups removed 6 and refused 295 ``different_albums``. Now the audit applies the album
  scope as a status of its own (``kept_by_album_scope``, with the albums, no ``remove_paths``).
* 287 of those 295 were standing refusals from earlier passes, previewed again: a remembered
  group is now checked with every member (unnamed members read from the database), and the
  preview gives the skipped groups one summary line.
* Two standing ``playlists_unreadable`` records from before 0.7.98 kept their groups out of every
  plan: transient standing refusals now expire when read.
* A batches preview of a day-old report said nothing while 147 paths were gone: ``report_stale``.
* The removal receipts did not say what was carried: ``user_data_carry`` per group and the
  journal's run id; ``library.duplicates.user_data.journal`` takes the planned run's id.

Synthetic MPEG files, temporary databases and in-process fakes; no Plex is contacted.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import (
    _fingerprint,
    _mp3,
    _network,
    _scan,
)
from tests.unit.automation.test_v0761_duplicate_copies import library as _library_fixture
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library, make_library

from beatneat.application.batch_planning import Refusal, RefusalMemory
from beatneat.application.duplicate_copies import load_rows
from beatneat.automation.batched_operations import DUPLICATES, BatchedOperations
from beatneat.automation.duplicate_receipts import (
    group_carry_receipt,
    latest_report,
    report_stale_document,
    standing_summary,
)
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import normalize_path

library = _library_fixture


@pytest.fixture
def carrying(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    yield from make_library(tmp_path, monkeypatch)


def _plan(service: AutomationService, paths: list[Path], **arguments: Any) -> dict[str, Any]:
    return service.invoke(
        "library.duplicates.remove.batches.preview",
        {"paths": [str(path) for path in paths], "synchronize_plex": False, **arguments},
    )


def _scoped_library(music: Path, service: AutomationService) -> dict[str, Path]:
    """A pair on one album (removable) and three copies of another song on two albums."""

    files = {
        "kept": _mp3(
            music / "Main Library" / "B-52s" / "Love Shack.mp3", title="Love Shack", kbps=320
        ),
        "hits": _mp3(
            music / "Device Copies" / "Love Shack.mp3",
            title="Love Shack",
            album="Party Hits",
            kbps=128,
            marker=b"FFFF",
        ),
        "hits_too": _mp3(
            music / "Other" / "Love Shack.mp3",
            title="Love Shack",
            album="Party Hits",
            kbps=96,
            marker=b"GGGG",
        ),
        "roam": _mp3(
            music / "Main Library" / "B-52s" / "Roam.mp3", title="Roam", kbps=320, marker=b"RRRR"
        ),
        "roam_copy": _mp3(
            music / "Device Copies" / "Roam.mp3", title="Roam", kbps=128, marker=b"SSSS"
        ),
    }
    _scan(service, music)
    _fingerprint(service, [files["kept"], files["hits"], files["hits_too"]], "d" * 64)
    _fingerprint(service, [files["roam"], files["roam_copy"]], "e" * 64)
    return files


def test_the_audit_reports_what_a_pass_removes(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    files = _scoped_library(music, service)

    audit = service.audit_duplicate_copies(report=True)
    lines = [
        json.loads(line)
        for line in Path(audit["report"]["path"]).read_text(encoding="utf-8").splitlines()
    ]
    plan = _plan(service, list(files.values()))

    groups = {tuple(sorted(line["remove_paths"] + line.get("album_scope_paths", []))): line
              for line in lines if line["kind"] == "group"}  # fmt: skip
    scoped = next(line for line in groups.values() if line["status"] == "kept_by_album_scope")
    assert scoped["remove_paths"] == [] and scoped["bytes_freed"] == 0
    assert sorted(scoped["album_scope_paths"]) == sorted(
        [str(files["hits"]), str(files["hits_too"])]
    )
    assert {entry["album"] for entry in scoped["albums"]} == {"Cosmic Thing", "Party Hits"}
    assert scoped["not_removable"] == ["different_albums"]
    copies = [line for line in groups.values() if line["status"] == "copies"]
    assert [line["remove_paths"] for line in copies] == [[str(files["roam_copy"])]]
    header = lines[0]
    assert header["kind"] == "header" and header["album_scope_status"] is True
    assert header["generated_at"].endswith("+00:00")
    summary = audit["summary"]
    assert summary["by_status"]["copies"] == 1 and summary["by_status"]["kept_by_album_scope"] == 1
    assert summary["kept_by_album_scope"] == {
        "groups": 1,
        "files": 2,
        "bytes": files["hits"].stat().st_size + files["hits_too"].stat().st_size,
    }
    assert "1 group(s) can be removed" in summary["removable_line"]
    # The report's copies groups are what the pass removes.
    assert plan["group_count"] == summary["removable_groups"] == 1
    assert plan["files_removed"] == summary["removable_files"] == 1
    assert plan["refused_by_reason"] == {"different_albums": 1}


def test_a_standing_refusal_is_skipped_with_members_the_call_did_not_name(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    files = _scoped_library(music, service)
    every = [files["kept"], files["hits"], files["hits_too"]]

    first = _plan(service, every)
    named = _plan(service, every[:2])
    service.update_settings({"duplicates_standing_refusal_members": "named_only"})
    before = _plan(service, every[:2])

    assert first["refused_by_reason"] == {"different_albums": 1}
    # Named without its third copy, the group still stands (that copy read from the database).
    assert named["standing_refusal_count"] == 1 and named["refused_by_reason"] == {}
    summary = named["standing_refusal_summary"]
    assert summary["groups"] == 1 and summary["files"] == 3
    assert summary["by_code"] == {"different_albums": 1}
    assert "skipped as standing refusals" in summary["line"]
    assert "retry_refused" in summary["line"]
    # 0.7.99 checked only named members: previewed and refused again.
    assert before["standing_refusal_count"] == 0
    assert before["refused_by_reason"] == {"different_albums": 1}
    assert before["standing_refusal_summary"] is None


def _remember(
    service: AutomationService, members: list[Path], code: str, group_id: str = "g" * 8
) -> None:
    rows = {normalize_path(Path(row.path)): row for row in load_rows(service.session_factory)}
    identity = BatchedOperations._members_identity([str(path) for path in members], rows)
    assert identity is not None
    RefusalMemory(service.session_factory).record(
        DUPLICATES,
        [
            Refusal(
                item=normalize_path(member),
                code=code,
                identity=identity,
                message="Plex did not answer.",
                detail={"members": [str(path) for path in members], "group_id": group_id},
            )
            for member in members
        ],
    )


def test_transient_standing_refusals_expire_when_read(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    files = _scoped_library(music, service)
    pair = [files["roam"], files["roam_copy"]]
    memory = RefusalMemory(service.session_factory)

    service.update_settings({"duplicates_transient_refusals": "keep"})
    _remember(service, pair, "playlists_unreadable")
    kept = _plan(service, pair)
    service.update_settings({"duplicates_transient_refusals": "expire_on_read"})
    expired = _plan(service, pair)

    # 0.7.99: a record from before 0.7.98 stood and kept the group out of every plan.
    assert kept["standing_refusal_count"] == 1 and kept["batch_count"] == 0
    assert expired["standing_refusal_count"] == 0
    assert expired["expired_transient_refusal_count"] == 2
    assert {entry["code"] for entry in expired["expired_transient_refusals"]} == {
        "playlists_unreadable"
    }
    assert expired["batch_count"] == 1 and expired["files_removed"] == 1
    assert memory.summary().get(DUPLICATES, {}).get("playlists_unreadable") is None


def test_a_stale_report_is_said_first(library: tuple[AutomationService, Path]) -> None:
    service, music = library
    files = _scoped_library(music, service)
    audit = service.audit_duplicate_copies(report=True)
    gone = [music / "Gone" / f"Song {index}.mp3" for index in range(3)]

    stale = _plan(service, [files["roam"], files["roam_copy"], *gone])
    fresh = _plan(service, [files["roam"], files["roam_copy"], gone[0]])
    service.update_settings({"duplicates_report_stale_percent": 0})
    never = _plan(service, [files["roam"], files["roam_copy"], *gone])

    assert next(iter(stale)) == "report_stale"
    report = stale["report_stale"]
    assert report["not_current"] == 3 and report["named_paths"] == 5
    assert report["share_gone"] == 0.6
    assert report["latest_report"]["path"] == audit["report"]["path"]
    assert report["next_step"] == {
        "operation": "library.duplicates.audit",
        "arguments": {"report": True},
    }
    assert stale["headline"].startswith("The duplicates report is stale. 3 of 5 paths (60%)")
    assert "Compare duplicates again" in stale["headline"]
    assert stale["batch_count"] == 1  # what is still current is planned
    assert "report_stale" not in fresh and "report_stale" not in never


def test_the_receipt_says_what_each_group_carried_and_the_journal_finds_it(
    carrying: _Library,
) -> None:
    carrying.plex.add_playlist("900", "Favorites", ["104"])

    plan = _plan(carrying.service, carrying.paths)
    result = carrying.service.invoke(
        "library.duplicates.remove.batches.execute",
        {
            "batches": plan["batches"],
            "confirmation_id": plan["confirmation_id"],
            "synchronize_plex": False,
        },
    )
    journal = carrying.service.invoke(
        "library.duplicates.user_data.journal", {"duplicates_run_id": result["batch_run_id"]}
    )
    by_run = carrying.service.invoke(
        "library.duplicates.user_data.journal", {"run_id": result["batch_run_id"]}
    )

    (batch,) = result["batches"]
    assert batch["status"] == "completed", batch
    assert batch["user_data_journal_run_id"] == batch["run_id"]
    (group,) = batch["groups"]
    carry = group["user_data_carry"]
    assert carry["nothing_to_carry"] is False
    assert carry["ratings"][0]["after"] == 8.0
    assert carry["plays_added"] == 7
    assert carry["collections"] == ["Road Trip"] and carry["labels"] == ["Party"]
    assert carry["other_tags"] == {"mood": ["Upbeat"]}
    assert carry["playlists"] == [
        {
            "removed_path": str(carrying.removed),
            "playlists": ["Favorites"],
            "target_path": str(carrying.kept),
        }
    ]
    assert carry["file_frames"][0]["written"] is True
    assert carry["journal_run_id"] == batch["run_id"]
    assert carry["states"] == {"CARRIED": 1}
    for words in ("rating 4 stars", "7 play(s)", "Favorites", "Road Trip", "Party", "Upbeat"):
        assert words in carry["summary"], words
    assert group["user_data_carry_ids"] == carry["carry_ids"]
    assert result["user_data_journal"]["run_ids"] == [batch["run_id"]]
    assert result["user_data_journal"]["arguments"] == {"duplicates_run_id": result["batch_run_id"]}
    # The planned run's id finds the carries journaled under the batch's run id.
    (entry,) = journal["entries"]
    assert journal["journal_run_ids"] == [result["batch_run_id"], batch["run_id"]]
    assert entry["run_id"] == batch["run_id"] and entry["id"] == carry["carry_ids"][0]
    assert entry["started"]["duplicate_batch_run_id"] == result["batch_run_id"]
    assert entry["started"]["duplicates_run_id"] == batch["run_id"]
    assert by_run["entries"] == []  # the journal's own run_id filter is unchanged


def test_a_group_without_user_data_says_nothing_to_carry_and_ids_only_says_less(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    _network(monkeypatch)  # removals go to verified managed recovery, never the Recycle Bin
    files = _scoped_library(music, service)
    other = [
        _mp3(music / "Main Library" / "B-52s" / "Deadbeat Club.mp3",
             title="Deadbeat Club", kbps=320,
             marker=b"DDDD"),
        _mp3(music / "Device Copies" / "Deadbeat Club.mp3", title="Deadbeat Club", kbps=128,
             marker=b"EEEE"),
    ]  # fmt: skip
    _scan(service, music)
    _fingerprint(service, other, "f" * 64)

    def remove(pair: list[Path]) -> dict[str, Any]:
        preview = service.preview_duplicate_copies_removal(paths=pair, synchronize_plex=False)
        return service.execute_duplicate_copies_removal(
            paths=pair, confirmation_id=str(preview["confirmation_id"]), synchronize_plex=False
        )

    removal = remove([files["roam"], files["roam_copy"]])
    service.update_settings({"duplicates_receipt_user_data": "ids_only"})
    second = remove(other)

    (group,) = removal["groups"]
    assert group["user_data_carry"]["nothing_to_carry"] is True
    assert group["user_data_carry"]["summary"] == "nothing to carry"
    assert group["user_data_carry"]["journal_run_id"] == removal["run_id"]
    assert removal["user_data_carry"]["journal"]["arguments"] == {
        "duplicates_run_id": removal["run_id"]
    }
    (plain,) = second["groups"]
    assert plain["status"] == "removed"
    assert "user_data_carry" not in plain and plain["user_data_carry_ids"] == []


def test_the_receipt_documents() -> None:
    assert group_carry_receipt([], [], playlists={}, journal_run_id=None)["summary"] == (
        "nothing to carry"
    )
    assert standing_summary([]) is None
    assert report_stale_document(named=4, not_current=1, percent=50, report=None) is None
    found = report_stale_document(named=4, not_current=2, percent=50, report=None)
    assert found is not None and "newest" not in found["headline"]
    assert report_stale_document(named=0, not_current=0, percent=50, report=None) is None


def test_latest_report_reads_the_newest_name(tmp_path: Path) -> None:
    assert latest_report(tmp_path / "none") is None
    (tmp_path / "duplicates-20261101T010203Z-0123abcd.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "duplicates-20261103T040506Z-89abcdef.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "duplicate-albums-broken-20261104T000000Z-00000000.jsonl").write_text(
        "", encoding="utf-8"
    )

    newest = latest_report(tmp_path)

    assert newest is not None
    assert newest["path"].endswith("duplicates-20261103T040506Z-89abcdef.jsonl")
    assert newest["generated_at"] == "2026-11-03T04:05:06+00:00"
    assert newest["age_hours"] > 0
