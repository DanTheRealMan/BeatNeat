"""0.9.9: the desktop's check of the credits and of the copied comments reads its whole scope.

Before, a page of 200 files was read at a time and every page loaded the write journal again, so
no number was the scope's. ``whole`` reads every written file from ``offset`` on with the journal
loaded once, counts every file, lists all a repair can change and the first of the others, and
stops between two chunks. ``folder`` keeps one folder. The pages of the other interfaces are as
they were. Synthetic files only.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_v0757_comment_frames as comments
from tests.unit.automation.test_v0753_credits_repair import (
    _credited_seed,
    _current_target,
)
from tests.unit.automation.test_v0753_credits_repair import _written as _written_credits

from beatneat.application.credits_audit import CreditsAuditItem
from beatneat.automation import comment_frame_operations, credits_operations
from beatneat.automation.credits_operations import CHECK_CHUNK, _kind, check_whole
from beatneat.db.left_out_files import LeftOut


@dataclass(frozen=True)
class _File:
    number: int
    kind: str

    @property
    def record_id(self) -> int:
        return self.number

    @property
    def path(self) -> str:
        return f"M:/Music/{self.number}.mp3"

    def document(self) -> dict[str, Any]:
        return {"number": self.number, "kind": self.kind}


def _check(files: list[_File], chunks: list[int], **more: Any) -> dict[str, Any]:
    def audit(chunk: Any) -> tuple[Any, dict[str, Any]]:
        chunks.append(len(chunk))
        kinds: dict[str, int] = {}
        for file in chunk:
            kinds[file.kind] = kinds.get(file.kind, 0) + 1
        return chunk, {"version": "one", "files": len(chunk), "by_status": kinds}

    values: dict[str, Any] = {
        "kind": lambda file: file.kind,
        "repairable": "lost",
        "limit": 5,
        "offset": 0,
        "progress": None,
        "is_cancelled": None,
        "text": "Read.",
        "left_out": LeftOut(),
    }
    return check_whole(files, audit, **{**values, **more})


def _stop_after(count: int) -> Callable[[], bool]:
    asked = iter(range(10_000))
    return lambda: next(asked) >= count


def test_every_file_is_counted_and_only_the_repairable_ones_are_all_listed() -> None:
    files = [_File(number, "lost" if number % 10 == 0 else "ok") for number in range(300)]
    chunks: list[int] = []
    seen: list[tuple[int, int | None]] = []

    result = _check(files, chunks, progress=lambda done, total, _text: seen.append((done, total)))

    assert max(chunks) == CHECK_CHUNK and sum(chunks) == 300
    assert result["summary"] == {
        "version": "one",
        "files": 300,
        "by_status": {"lost": 30, "ok": 270},
    }
    kinds = [item["kind"] for item in result["items"]]
    assert kinds.count("lost") == 30 and kinds.count("ok") == 5
    assert result["scanned"] == result["written_files_total"] == 300
    assert result["next_offset"] is None and "cancelled" not in result
    assert result["summary_scope"] == "scope" and result["read_only"] is True
    assert seen[-1] == (300, 300)


def test_a_stopped_check_says_where_to_go_on_and_the_rest_adds_up() -> None:
    files = [_File(number, "lost" if number % 10 == 0 else "ok") for number in range(300)]
    first = _check(files, [], is_cancelled=_stop_after(2))
    assert first["cancelled"] is True
    assert first["scanned"] == first["next_offset"] == 2 * CHECK_CHUNK

    rest = _check(files, [], offset=first["next_offset"], is_cancelled=lambda: False)
    assert rest["offset"] == first["next_offset"] and rest["next_offset"] is None
    assert first["scanned"] + rest["scanned"] == 300
    lost = [
        item["number"] for part in (first, rest) for item in part["items"] if item["kind"] == "lost"
    ]
    assert lost == list(range(0, 300, 10))


def test_an_empty_scope_has_nothing_to_list() -> None:
    result = _check([], [])
    assert result["items"] == [] and result["summary"] == {} and result["scanned"] == 0
    assert result["next_offset"] is None


def test_a_file_whose_only_losses_stay_is_counted_apart() -> None:
    def item(status: Any, notes: list[str]) -> CreditsAuditItem:
        return CreditsAuditItem(1, Path("M:/Music/a.mp3"), status, "", [], not_repaired=notes)

    assert _kind(item("ok", [])) == "ok"
    assert _kind(item("ok", ["joined_frame_not_writable"])) == "beyond_repair"
    assert _kind(item("lost", ["joined_frame_not_writable"])) == "lost"
    assert _kind(item("unverifiable", [])) == "unverifiable"


def _loads(monkeypatch: pytest.MonkeyPatch, module: Any) -> list[int]:
    loads: list[int] = []
    load = module.load_write_journal
    monkeypatch.setattr(
        module, "load_write_journal", lambda *args, **more: loads.append(1) or load(*args, **more)
    )
    return loads


def test_the_credits_check_covers_the_library_or_one_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seeded, _original = _written_credits(tmp_path, monkeypatch, journal=True, copy=False)
    try:
        target = _current_target(service, seeded)
        loads = _loads(monkeypatch, credits_operations)
        whole = service.audit_credits(limit=1, whole=True)
        assert loads == [1]
        assert [Path(item["path"]) for item in whole["items"]] == [target]
        assert whole["summary"]["by_status"] == {"lost": 1}
        assert whole["summary"]["beyond_repair"] == 0 and whole["summary"]["repairable"] == 1

        inside = service.audit_credits(whole=True, folder=target.parent)
        assert inside["written_files_total"] == 1 and inside["scanned"] == 1
        beside = service.audit_credits(whole=True, folder=target.parent.with_name("Other"))
        assert beside["written_files_total"] == 0 and beside["items"] == []
        # A folder that only starts with the same letters is another folder.
        part = target.parent.with_name(target.parent.name[:-1])
        assert service.audit_credits(whole=True, folder=part)["written_files_total"] == 0

        # A page is as it was for the interfaces that name no scope.
        page = service.audit_credits(limit=1)
        assert page["summary_scope"] == "page" and page["limit"] == 1
        assert "beyond_repair" not in page["summary"]
    finally:
        service.close()


def test_the_comment_check_covers_the_library_or_one_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, target = comments._written(tmp_path, monkeypatch)
    try:
        loads = _loads(monkeypatch, comment_frame_operations)
        whole = service.audit_comment_frames(limit=1, whole=True)
        assert loads == [1]
        assert [Path(item["path"]) for item in whole["items"]] == [target]
        assert whole["summary"]["repairable"] == 1
        assert whole["summary"]["files_audited"] == whole["written_files_total"]

        assert service.audit_comment_frames(whole=True, folder=target.parent)["scanned"] == 1
        beside = service.audit_comment_frames(whole=True, folder=target.parent.with_name("Other"))
        assert beside["written_files_total"] == 0 and beside["items"] == []
        assert service.audit_comment_frames(limit=1)["summary_scope"] == "page"
    finally:
        service.close()


__all__ = ["_credited_seed"]  # the autouse fixture that gives the seeded file its credits
