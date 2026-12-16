"""Desktop: the credits tool's recorded fake automation service and its texts (0.7.55).

0.8.36 (part RD): Credits opens on the Tools page with every option of
its window (tests/ui/test_v0836rd_tool_pages.py). 0.8.37 (part RD2, stage 2): the window
(``CreditsDialog``) retired with the comment-frames, duplicate-copies and Plex-artist windows built
on it; the fake service and the text helpers' test stay here (``ui/credit_details.py``)."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from beatneat.ui.credit_details import (
    changes_text,
    file_details_text,
    in_folder,
    not_repaired_text,
    refusal_text,
    values_text,
)

UNDO_ID = "b" * 32
LOST = "C:/Music/A/01 Lost.mp3"
LOST_TOO = "C:/Music/B/02 Lost Too.mp3"
UNVERIFIABLE = "C:/Music/A/03 Unverifiable.mp3"
LATER = "C:/Music/C/04 Later.mp3"


def _item(path: str, status: str, **extra: Any) -> dict[str, Any]:
    repairable = status == "lost"
    return {
        "path": path,
        "record_id": abs(hash(path)) % 1000,
        "format": "mp3",
        "status": status,
        "reason": f"The {status} reason.",
        "writes": [
            {
                "operation_id": "a" * 32,
                "kind": "metadata",
                "occurred_at": "2026-01-02T03:04:05",
                "credit_fields": ["producer"],
                "journaled_before_state": False,
            }
        ],
        "evidence": (
            {
                "kind": "retained_backup",
                "path": "D:/Backups/01 Lost.mp3",
                "operation_id": "a" * 32,
                "occurred_at": "2026-01-02T03:04:05",
                "credits": {
                    "people": [["TIPL", "engineer", "Eve"], ["TIPL", "producer", "Pat"]],
                    "composer": ["Ann", "Bob"],
                    "producer": ["Pat"],
                    "publisher": [],
                },
            }
            if repairable
            else None
        ),
        "current": {
            "people": [["TIPL", "producer", "Pat"]],
            "composer": ["Ann/Bob"],
            "producer": ["Pat"],
            "publisher": [],
        },
        "comparison": (
            {
                "lost_roles": [["engineer", "Eve"]],
                "producer_collapsed": False,
                "composer_lost": ["Ann", "Bob"],
                "publisher_lost": [],
                "producer_changed_by_an_approved_write": False,
                "joined_frames": ["TSRC"],
            }
            if repairable
            else None
        ),
        "probable_collapse": status == "unverifiable",
        "not_repaired": ["joined_frame_not_representable"] if repairable else [],
        "planned": (
            {
                "involved_people": None,
                "exact_credits": None,
                "changes": [
                    {
                        "field": "involved_people",
                        "before": [["producer", "Pat"]],
                        "after": [["engineer", "Eve"], ["producer", "Pat"]],
                        "frame": "TIPL",
                    },
                    {"field": "composer", "before": ["Ann/Bob"], "after": ["Ann", "Bob"]},
                    {"field": "TSRC", "before": ["X1/X2"], "after": ["X1", "X2"]},
                ],
            }
            if repairable
            else None
        ),
        "repairable": repairable,
        **extra,
    }


class FakeCreditsService:
    """The four credits operations of AutomationService, recorded (called on worker threads)."""

    def __init__(self, *, undo_available: bool = True, fail_audit: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.threads: set[int] = set()
        self.undo_available = undo_available
        self.fail_audit = fail_audit

    def _record(self, name: str, **arguments: Any) -> None:
        self.threads.add(threading.get_ident())
        self.calls.append((name, arguments))

    def audit_credits(
        self,
        *,
        paths: Sequence[Path] | None = None,
        statuses: Sequence[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        report: bool = False,
        progress: Callable[[int, int | None, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        self._record("audit", paths=paths, statuses=statuses, limit=limit, offset=offset)
        if self.fail_audit:
            raise ValueError("The database is busy.")
        if progress is not None:
            progress(2, 2, "Credits compared.")
        if offset == 0:
            items = [
                _item(LOST, "lost"),
                _item(LOST_TOO, "lost"),
                _item(UNVERIFIABLE, "unverifiable"),
            ]
            next_offset: int | None = limit
        else:
            items = [_item(LATER, "lost")]
            next_offset = None
        by_status: dict[str, int] = {}
        for item in items:
            by_status[item["status"]] = by_status.get(item["status"], 0) + 1
        return {
            "items": items,
            "count": len(items),
            "matching": len(items),
            "written_files_total": limit + 1,
            "scanned": limit if offset == 0 else 1,
            "offset": offset,
            "limit": limit,
            "next_offset": next_offset,
            "statuses": list(statuses or ["lost", "unverifiable", "changed_since_write"]),
            "summary": {
                "by_status": by_status,
                "repairable": sum(1 for item in items if item["repairable"]),
                "not_repaired": {"joined_frame_not_representable": 2},
            },
            "status_messages": {},
            "read_only": True,
            "next_action": "library.credits.repair.preview",
        }

    def preview_credits_repair(self, *, paths: Sequence[Path]) -> dict[str, Any]:
        self._record("preview", paths=list(paths))
        written = [path for path in paths if Path(path) != Path(LOST_TOO)]
        refused = [
            {
                "path": str(path),
                "reason": "not_writable_staging",
                "predicted": True,
                "field": "TSRC",
                "cause": "not_representable",
                "message": "The staged copy could not be written.",
            }
            for path in paths
            if Path(path) == Path(LOST_TOO)
        ]
        return {
            "confirmation_id": "c" * 64,
            "files": [
                {
                    "path": str(path),
                    "target_path": str(path),
                    "changes": [
                        {"field": "composer", "before": ["Ann/Bob"], "after": ["Ann", "Bob"]}
                    ],
                    "evidence": None,
                    "comparison": None,
                }
                for path in written
            ],
            "file_count": len(written),
            "fields_changed": {"composer": len(written), "involved_people": len(written)},
            "refused": refused,
            "refused_count": len(refused),
            "refused_by_reason": {"not_writable_staging": len(refused)} if refused else {},
            "skipped": [],
            "skipped_count": 0,
            "recovery_capacity": {"allowed": True, "low_disk_warning": False, "message": "ok"},
            "undo": {"available": True, "note": "Undo restores every file of one repair."},
        }

    def execute_credits_repair(
        self,
        *,
        confirmation_id: str,
        paths: Sequence[Path],
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        self._record("execute", confirmation_id=confirmation_id, paths=list(paths))
        if progress is not None:
            progress(1, 1, "Written.")
        return {
            "operation_id": "d" * 32,
            "status": "partial",
            "message": None,
            "files": [
                {"path": LOST, "target_path": LOST, "changes": [{"field": "composer"}]},
            ],
            "file_count": 1,
            "failed_files": [
                {"path": LATER, "reason": "write_failed", "message": "Verification failed."}
            ],
            "failed_count": 1,
            "isolated_failures": [
                {
                    "round": 1,
                    "path": LATER,
                    "reason": "write_failed",
                    "message": "Verification failed.",
                    "files_restored": 2,
                }
            ],
            "not_written": [],
            "refused": [
                {
                    "path": LOST_TOO,
                    "reason": "not_writable_staging",
                    "predicted": True,
                    "message": "The staged copy could not be written.",
                }
            ],
            "undo": {
                "available": self.undo_available,
                "operation_id": UNDO_ID,
                "kind": "bulk",
                "note": "Database history only keeps no backups.",
            },
        }

    def undo_credits_repair(self, operation_id: str) -> dict[str, Any]:
        self._record("undo", operation_id=operation_id)
        return {"operation_id": operation_id, "restored_count": 1, "restored": [LOST]}


def _names(service: FakeCreditsService) -> list[str]:
    return [name for name, _arguments in service.calls]


def test_texts_explain_a_file() -> None:
    item = _item(LOST, "lost")
    assert changes_text(item) == "involved people, composer, TSRC"
    assert changes_text({"planned": None}) == "none"
    assert not_repaired_text({"not_repaired": ["some_new_code"]}) == "some new code"
    assert refusal_text({"reason": "not_writable_staging", "predicted": True}) == (
        "not writable staging (predicted)"
    )
    assert refusal_text({"reason": "outside_library_root"}) == "outside library root"
    assert refusal_text({"reason": "same_failure_class", "field": "composer"}) == (
        "same failure class (composer)"
    )
    assert values_text(["A; B"]) == '"A; B"' and values_text(["A", "B"]) == '"A", "B"'
    assert values_text([]) == "(none)"
    text = file_details_text(item)
    assert "Roles dropped: engineer: Eve" in text and "Composer values lost" in text
    assert "Frames whose values were joined with '/': TSRC" in text
    assert "Credits in the evidence:" in text and "Credits in the file now:" in text
    assert in_folder("C:/Music/A/x.mp3", "c:\\music\\a\\")
    assert not in_folder("C:/Music/AB/x.mp3", "C:/Music/A")
    assert in_folder("C:/Music/AB/x.mp3", "")
