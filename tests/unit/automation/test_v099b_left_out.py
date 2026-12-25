"""0.9.9: a check counts what it could not check.

The files the last scan could not reach or could not read were no part of a check, so with the
drive away "every file is right" was said of none. The checks of the files BeatNeat wrote and of
the files named as another format count them by reason, from the records they read anyway. A file
that is away now is not "changed", one that another program holds open is counted, and an approval
whose file is away still waits. A file that is gone is counted apart (``test_v099_files_gone``).
Synthetic files only.
"""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB
from sqlalchemy import update
from tests.unit.automation import test_v0757_comment_frames as comments
from tests.unit.automation import test_v0863_rolled_back_approvals as rolled
from tests.unit.automation.test_v0750_release_identity import _picard_seed, _written_library
from tests.unit.automation.test_v0753_credits_repair import _credited_seed, _current_target
from tests.unit.automation.test_v0753_credits_repair import _written as _written_credits

from beatneat.application import recovery_availability
from beatneat.audio.synthetic_media import mp4_aac_bytes
from beatneat.automation import content_mismatch_operations as formats
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.db.left_out_files import GONE, SCAN_FAILED, UNREACHABLE, LeftOut
from beatneat.db.models import InventoryRecordModel

__all__ = ["_credited_seed", "_picard_seed"]  # autouse fixtures: the seeded files' tags

_REMOVED = "Moved to the recovery folder from duplicate evidence."


def mark(service: Any, status: str, *paths: Path, message: str | None = None) -> None:
    """The last scan left these records (all without ``paths``) in ``status``."""

    with service.session_factory.begin() as session:
        statement = update(InventoryRecordModel).values(status=status, error_message=message)
        if paths:
            names = [str(path) for path in paths]
            statement = statement.where(InventoryRecordModel.path.in_(names))
        session.execute(statement)


@contextmanager
def held_open(path: Path) -> Iterator[None]:
    """Another program holds the file and shares it with nobody."""

    windows: Any = ctypes
    kernel = windows.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
    try:
        yield
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def test_only_a_record_the_scan_left_is_counted() -> None:
    left = LeftOut()
    left.add("a.mp3", "error", "The tags could not be read.")
    left.add("b.mp3", "unavailable", MISSING_FROM_SCAN_REASON)
    left.add("c.mp3", "unavailable", None)
    left.add("d.mp3", "unavailable", _REMOVED)  # BeatNeat took it out of the Library
    left.add("e.mp3", "unavailable", UNREACHABLE_AT_SCAN_REASON)
    assert left.document(named=True) == {
        "count": 3,
        "by_reason": {UNREACHABLE: 2, SCAN_FAILED: 1},
        GONE: 1,
        "files": [
            {"path": "a.mp3", "reason": SCAN_FAILED},
            {"path": "c.mp3", "reason": UNREACHABLE},
            {"path": "e.mp3", "reason": UNREACHABLE},
        ],
    }
    assert "files" not in left.document()


def test_the_check_of_the_release_ids_counts_them_in_its_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch)
    try:
        mark(service, "unavailable", files["set"], message=UNREACHABLE_AT_SCAN_REASON)
        mark(service, "error", files["ok"])
        mark(service, "unavailable", files["unverified"], message=_REMOVED)
        steps: list[tuple[int, int | None]] = []
        whole = service.audit_release_ids(
            whole=True, progress=lambda done, total, _text: steps.append((done, total))
        )
        assert whole["written_files_total"] == whole["scanned"] == 1
        assert whole["left_out"]["by_reason"] == {UNREACHABLE: 1, SCAN_FAILED: 1}
        assert {item["path"] for item in whole["left_out"]["files"]} == {
            str(files["set"]),
            str(files["ok"]),
        }
        assert steps[-1] == (3, 3)  # they are part of the scope from the start
        # Only of the folder or the files that were asked for; a page counts them too.
        folder = service.audit_release_ids(whole=True, folder=files["ok"].parent)
        assert folder["left_out"]["by_reason"] == {UNREACHABLE: 0, SCAN_FAILED: 1}
        named = service.audit_release_ids(whole=True, paths=[files["remove"], files["set"]])
        assert named["left_out"]["count"] == 1 and named["scanned"] == 1
        both = {"count": 2, "by_reason": {UNREACHABLE: 1, SCAN_FAILED: 1}, GONE: 0}
        assert service.audit_release_ids()["left_out"] == both
        # A scan has looked for it since: it is gone, and no part of the check.
        mark(service, "unavailable", files["set"], message=MISSING_FROM_SCAN_REASON)
        steps.clear()
        whole = service.audit_release_ids(
            whole=True, progress=lambda done, total, _text: steps.append((done, total))
        )
        assert whole["left_out"][GONE] == whole["left_out"]["count"] == 1
        assert [item["path"] for item in whole["left_out"]["files"]] == [str(files["ok"])]
        assert steps[-1] == (2, 2)
    finally:
        service.close()


def _credits(tmp_path: Path, patch: pytest.MonkeyPatch) -> tuple[Any, Path, Callable[..., Any]]:
    service, seeded, _copy = _written_credits(tmp_path, patch, journal=True, copy=False)
    return service, _current_target(service, seeded), service.audit_credits


def _comments(tmp_path: Path, patch: pytest.MonkeyPatch) -> tuple[Any, Path, Callable[..., Any]]:
    service, _seeded, target = comments._written(tmp_path, patch)
    return service, target, service.audit_comment_frames


@pytest.mark.parametrize("written", [_credits, _comments])
def test_a_written_file_that_is_away_did_not_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    written: Callable[..., tuple[Any, Path, Callable[..., Any]]],
) -> None:
    service, target, audit = written(tmp_path, monkeypatch)
    try:
        target.rename(target.with_suffix(".away"))
        for scope in ({}, {"folder": target.parent}):
            assert audit(whole=True, **scope)["summary"]["by_status"] == {"unreadable": 1}
        target.with_suffix(".away").rename(target)
        for status, reason in (("unavailable", UNREACHABLE), ("error", SCAN_FAILED)):
            mark(service, status)
            checked = audit(whole=True)
            assert (checked["written_files_total"], checked["items"]) == (0, [])
            assert checked["left_out"]["files"] == [{"path": str(target), "reason": reason}]
    finally:
        service.close()


@pytest.mark.parametrize("written", [_credits, _comments])
def test_a_change_the_last_scan_did_not_see_is_open(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    written: Callable[..., tuple[Any, Path, Callable[..., Any]]],
) -> None:
    service, target, audit = written(tmp_path, monkeypatch)
    try:
        tags = ID3(target)
        tags.setall("TALB", [TALB(encoding=3, text=["Harbor Lights"])])
        tags.save(target, v2_version=3)
        for expected in ("changed_since_scan", "changed_since_write"):
            for scope in ({"whole": True}, {}, {"paths": [target]}):
                found = audit(**scope)
                assert found["summary"]["by_status"] == {expected: 1}
                # Both are named without being asked for, and nothing is planned for either.
                assert [item["status"] for item in found["items"]] == [expected]
                assert not found["items"][0]["repairable"]
                assert expected in found["status_messages"] if "status_messages" in found else True
            service.scan(selected_files=[target])  # the Library knows it from now on
    finally:
        service.close()


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, dict[str, Path]]]:
    album = tmp_path / "Music" / "Tide Pool" / "Low Tide"
    album.mkdir(parents=True)
    files = {name: album / f"{name}.m4a" for name in ("away", "held", "odd", "right", "scan")}
    files["wrong"] = album / "wrong.mp3"
    for path in files.values():
        path.write_bytes(mp4_aac_bytes(seconds=2.0, kbps=96, title=path.stem))
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    service.add_root(tmp_path / "Music")
    service.scan(roots=[tmp_path / "Music"])
    try:
        yield service, files
    finally:
        service.close()


@pytest.mark.skipif(sys.platform != "win32", reason="a file nobody else may open is Windows'")
def test_a_file_held_open_away_or_of_no_known_format_is_counted(
    library: tuple[AutomationService, dict[str, Path]], tmp_path: Path
) -> None:
    service, files = library
    files["away"].unlink()
    files["odd"].write_bytes(b"\x00" * 64)
    mark(service, "error", files["scan"])
    with held_open(files["held"]):
        whole = service.content_mismatch_audit()
        folder = service.content_mismatch_audit(roots=[files["held"].parent])
        other = service.content_mismatch_audit(roots=[tmp_path / "Other"])
        named = service.content_mismatch_audit(paths=[files["held"], files["scan"]])
    for result in (whole, folder):
        counts = result["counts"]
        assert (counts["files"], counts["checked"], counts["to_rename"]) == (5, 5, 1)
        assert (counts["unreadable"], counts["unrecognized"]) == (2, 1)
        by_reason = {UNREACHABLE: 0, SCAN_FAILED: 1}
        assert counts["left_out"] == {"count": 1, "by_reason": by_reason, GONE: 0}
        assert {(Path(item["path"]).stem, item["reason"]) for item in result["not_checked"]} == {
            ("away", "unreadable"),
            ("held", "unreadable"),
            ("odd", "unrecognized"),
            ("scan", SCAN_FAILED),
        }
    assert other["counts"]["left_out"]["count"] == other["counts"]["files"] == 0
    assert (named["counts"]["unreadable"], named["counts"]["left_out"]["count"]) == (1, 1)


def test_a_paused_check_keeps_what_it_could_not_read(
    library: tuple[AutomationService, dict[str, Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, files = library
    monkeypatch.setattr(formats, "_CHUNK", 1)
    files["away"].unlink()  # the first of them all
    asked = iter(range(100))
    saved: list[dict[str, Any]] = []
    first = service.content_mismatch_audit(
        is_cancelled=lambda: next(asked) >= 2, save_checkpoint=saved.append
    )
    assert first["cancelled"] and first["counts"]["unreadable"] == 1
    rest = service.content_mismatch_audit(checkpoint=saved[-1])
    assert (rest["counts"]["checked"], rest["counts"]["unreadable"]) == (6, 1)
    assert [Path(item["path"]).stem for item in rest["not_checked"]] == ["away"]
    # A position of an earlier version holds no such number: the check starts over.
    old = {**saved[-1], "version": 1}
    started: list[int] = []
    service.content_mismatch_audit(checkpoint=old, restart_count=lambda: started.append(1))
    assert started == [1]


@pytest.mark.parametrize(
    ("how", "reason", "outcome"),
    [
        ("away", "drive_away", "not_checked"),
        ("gone", "missing", "not_checked"),
        ("scan", "not_at_scan", "not_checked"),
        ("scan found it gone", "gone", "settled"),
        ("removed", "unavailable", "settled"),
        ("changed", "file_changed", "cannot"),
    ],
)
def test_an_approval_waits_for_a_file_that_is_away(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str, reason: str, outcome: str
) -> None:
    service, selections = rolled._library(tmp_path, "away", 3)
    try:
        rolled._failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=2)
        for path in (Path(item["path"]) for item in selections):
            if how in {"away", "gone"}:
                path.rename(path.with_suffix(".away"))
            elif how == "changed":
                path.write_bytes(path.read_bytes() + b"\x00")
            else:
                message = {
                    "scan": UNREACHABLE_AT_SCAN_REASON,
                    "scan found it gone": MISSING_FROM_SCAN_REASON,
                }.get(how, _REMOVED)
                mark(service, "unavailable", path, message=message)
        if how == "away":
            monkeypatch.setattr(recovery_availability, "accessible", lambda *_a, **_k: False)
        preview = service.preview_rolled_back_approvals()
        left = [*preview["left_out"], *preview["not_in_library"]]
        assert preview["items"] == [] and len(left) == 2
        assert {(item["reason"], item["outcome"]) for item in left} == {(reason, outcome)}
        if how == "scan":  # a file on a disconnected drive has not left the Library
            assert preview["not_in_library"] == []
            assert {item["reason_text"] for item in left} == {
                "The last scan did not find this file. Connect its drive or scan its folder, "
                "then check again."
            }
        counts = preview["counts"]
        assert (counts["not_checked"], counts["cannot"]) == (
            2 * (outcome == "not_checked"),
            2 * (outcome == "cannot"),
        )
        assert ("needs giving back" in preview["summary"]) == (outcome == "settled")
    finally:
        service.close()
