"""A single checked list, confirmation and Undo around bounded repair transactions."""

from pathlib import Path

import pytest

from beatneat.ui import messages_review as run_words
from beatneat.ui.content_mismatch_tool import ContentMismatchTool
from beatneat.ui.earlier_writes_tools import CommentFramesTool, CreditsTool
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.tool_model import ToolRow


class Repairs:
    def __init__(self, tool):
        self.tool = tool
        self.checked = []
        self.written = []
        self.undone = []
        self.reject = None
        self.no_backup = False
        self.refuse_undo = None
        self.limit = None  # how many files the recovery folder may hold
        self.held = 0

    def row(self, i):
        path = f"song{i}.mp3"
        change = {"field": "composer", "before": ["A"], "after": ["B"]}
        payload = {
            "suggested_path": f"song{i}.flac",
            "planned": {"changes": [change], "value": "A"},
        }
        return ToolRow(path, (path,), "", payload=payload)

    def plan(self, paths, **_):
        assert len(paths) <= 256
        self.checked.extend(paths)
        files = []
        for path in paths:
            i = int(path.stem[4:])
            files.append(
                {
                    "path": str(path),
                    "target_path": str(
                        path.with_suffix(".flac")
                        if isinstance(self.tool, ContentMismatchTool)
                        else path
                    ),
                    "changes": self.tool._shown_changes(self.row(i)),
                    "status": "ready",
                }
            )
        plan = {
            "items": files,
            "files": files,
            "confirmation_id": str(paths[0]),
            "undo": {"available": not self.no_backup},
        }
        if self.limit is not None:
            allowed = self.held + len(paths) <= self.limit
            plan["recovery_capacity"] = {
                "allowed": allowed,
                "message": "",
                "planned_file_count": len(paths),
                "planned_bytes": len(paths) * 1000,
                "current_file_count": self.held,
                "current_bytes": self.held * 1000,
                "maximum_file_count": self.limit,
                "maximum_bytes": 10**12,
                "disk_free_bytes": 10**12,
            }
            if not allowed and self.tool.raises_limits:
                size = self.held + len(paths)
                plan["raise_limits"] = {
                    "files": size,
                    "size": size * 1000,
                    "count": len(paths),
                    "needed": len(paths) * 1000,
                    "file_limit": self.limit,
                    "byte_limit": 10**12,
                }
                # As the services bind it: the folder's figures are part of the confirmation.
                plan["raise_confirmation_id"] = f"{paths[0]} {size}"
                plan["confirmation_id"] = None
        return plan

    preview_credits_repair = preview_release_id_repair = preview_comment_frames_repair = (
        preview_content_mismatch_rename
    ) = plan

    def execute(self, paths, confirmation_id, **_):
        now = self.plan(paths)
        assert confirmation_id == (now["confirmation_id"] or now["raise_confirmation_id"])
        confirmation_id = str(paths[0])
        self.held += len(paths)
        if self.reject == confirmation_id:
            raise ValueError("Changed since preview.")
        self.written.extend(paths)
        return {
            "files": [{"path": str(p), "changes": []} for p in paths],
            "file_count": len(paths),
            "changes": [{"source": str(p), "target": str(p.with_suffix(".flac"))} for p in paths],
            "undo": {"available": True, "operation_id": confirmation_id},
        }

    execute_credits_repair = execute_release_id_repair = execute_comment_frames_repair = (
        execute_content_mismatch_rename
    ) = execute

    def undo(self, key):
        if self.refuse_undo == key:
            raise ValueError("Changed after repair.")
        self.undone.append(key)
        return {"restored_count": 1, "restored_paths": [key]}

    undo_credits_repair = undo_release_id_repair = undo_comment_frames_repair = (
        undo_content_mismatch_rename
    ) = undo


@pytest.mark.parametrize(
    "kind", [CreditsTool, ReleaseIdsTool, CommentFramesTool, ContentMismatchTool]
)
@pytest.mark.parametrize("n", [1, 257, 1001])
def test_every_selected_repair_reaches_apply_and_one_undo(kind, n):
    tool = kind()
    service = Repairs(tool)
    rows = [service.row(i) for i in range(n)]
    expected = [Path(row.key) for row in rows]
    plan = tool.preview(service, rows)
    assert service.checked == expected
    assert plan.count == n and len(plan.spec.rows) == n
    progress = []
    done = tool.apply(service, plan, lambda i, total, _: progress.append((i, total)))
    assert done.count == n and service.written == expected
    assert len(done.written) == n and done.written[-1] == rows[-1].key
    if n > 256:
        assert progress[-1] == (n, n)
    tool.undo(service, done.undo_operation_id)
    assert service.undone == [str(p) for p in expected[::256][::-1]]


def test_a_late_refusal_preserves_earlier_receipts_and_undo_retries_only_remaining():
    tool = ContentMismatchTool()
    service = Repairs(tool)
    rows = [service.row(i) for i in range(1001)]
    plan = tool.preview(service, rows)
    service.reject = rows[512].key
    done = tool.apply(service, plan, lambda *_: None)
    assert done.count == 512 and done.problems and rows[-1].key in done.not_reached
    service.refuse_undo = rows[0].key
    partial = tool.undo(service, done.undo_operation_id)
    assert partial.keep_undo
    service.refuse_undo = None
    tool.undo(service, done.undo_operation_id)
    assert service.undone == [rows[256].key, rows[0].key]


def test_no_undo_stops_a_large_tag_repair_before_confirmation():
    tool = CreditsTool()
    service = Repairs(tool)
    service.no_backup = True
    plan = tool.preview(service, [service.row(i) for i in range(257)])
    assert plan.spec is None and "backup" in plan.message.lower()
    assert not service.written


@pytest.mark.parametrize("limit", [100, 300, 1000])
def test_the_question_counts_the_space_of_all_parts_and_every_part_is_written(limit):
    tool = CreditsTool()
    service = Repairs(tool)
    service.limit = limit
    rows = [service.row(i) for i in range(1001)]
    plan = tool.preview(service, rows)
    # Asked once, for the whole choice: also when the first part alone would fit.
    assert plan.spec.confirm_label == run_words.RUN_RAISE()
    assert "1,001 backups" in plan.spec.summary and f"{limit:,} files" in plan.spec.summary
    done = tool.apply(service, plan, lambda *_: None)
    assert done.count == 1001 and not done.problems
    assert service.written == [Path(row.key) for row in rows]
    tool.undo(service, done.undo_operation_id)
    assert len(service.undone) == 4


def test_no_question_about_space_while_everything_fits():
    tool = CreditsTool()
    service = Repairs(tool)
    service.limit = 1001
    rows = [service.row(i) for i in range(1001)]
    plan = tool.preview(service, rows)
    service.checked.clear()
    assert plan.spec.confirm_label != run_words.RUN_RAISE()
    assert tool.apply(service, plan, lambda *_: None).count == 1001


def test_more_in_the_recovery_folder_than_confirmed_ends_the_repair_and_says_so():
    tool = CreditsTool()
    service = Repairs(tool)
    service.limit = 300
    plan = tool.preview(service, [service.row(i) for i in range(600)])

    def other(done, *_):
        if done == 256:
            service.held += 1000  # something else wrote there meanwhile

    done = tool.apply(service, plan, other)
    assert done.count == 256 and done.problems == (run_words.RUN_FOLDER_CHANGED(),)
    assert len(done.not_reached) == 344 and done.undo_operation_id


def test_a_repair_that_cannot_ask_for_space_says_so_before_the_first_write():
    tool = ContentMismatchTool()
    service = Repairs(tool)
    service.limit = 300
    plan = tool.preview(service, [service.row(i) for i in range(600)])
    assert plan.spec is None and "600 backups" in plan.message
    assert not service.written


def test_cancel_between_repairs_keeps_undo_and_not_reached():
    tool = CreditsTool()
    service = Repairs(tool)
    rows = [service.row(i) for i in range(501)]
    plan = tool.preview(service, rows)
    done = tool.apply_with_stop(service, plan, lambda *_: None, lambda: bool(service.written))
    assert done.cancelled and done.count == 256
    assert done.not_reached == tuple(row.key for row in rows[256:])
    tool.undo(service, done.undo_operation_id)
    assert service.undone == [rows[0].key]


@pytest.mark.parametrize("kind", [CreditsTool, ContentMismatchTool])
def test_an_unselected_file_in_a_later_plan_stops_the_question(kind):
    tool = kind()
    service = Repairs(tool)
    rows = [service.row(i) for i in range(257)]

    def wrong(paths, **options):
        return service.plan([Path("song500.mp3")] if len(paths) == 1 else paths)

    service.preview_credits_repair = service.preview_content_mismatch_rename = wrong
    plan = tool.preview(service, rows)
    assert plan.spec is None
