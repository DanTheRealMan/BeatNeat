"""The budget is for simultaneous originals, with a separate scope for the rest."""

from pathlib import Path

import pytest
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.automation.test_release_fill_batches import finished as finished

from beatneat.automation import release_fill as fill
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor_batches import TAG_BATCH_APPLY, TAG_BATCH_ITEMS


def test_database_history_reserves_one_largest_original(finished, monkeypatch):
    service, tracks, flags, _ = finished
    flags.update(backup_strategy="database_history", recovery_max_file_count=1)
    calls = []
    original = AutomationService._recovery_capacity

    def capacity(self, folder, **kwargs):
        calls.append((kwargs["planned_file_count"], kwargs["planned_bytes"], kwargs["reserve"]))
        return original(self, folder, **kwargs)

    monkeypatch.setattr(AutomationService, "_recovery_capacity", capacity)
    plan = preview(service, whole_library=True)
    largest = max(Path(t["path"]).stat().st_size for t in tracks[:4])
    assert plan["write_count"] == 4 and plan["backup_bytes"] == largest
    assert apply(service, plan)["written"] == 4
    assert calls[0] == (1, 0, False) and calls[-2:] == [(1, largest, False), (1, largest, True)]


def test_unreleased_temporary_original_is_counted_before_the_next_write(finished, monkeypatch):
    service, _, flags, _ = finished
    flags.update(backup_strategy="database_history", recovery_max_file_count=1)
    plan = preview(service, whole_library=True)
    monkeypatch.setattr(fill, "release_after_write", lambda *_: "Original left in recovery.")
    job = service.invoke(TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]})
    assert job["status"] == "paused" and job["result"]["written"] == 1
    assert "recovery" in job["result"]["message"]


@pytest.mark.parametrize("mode", ["file_count", "disk_space"])
def test_kept_originals_stop_at_limit_and_return_the_exact_unexamined_selection(finished, mode):
    service, tracks, flags, _ = finished
    order = [tracks[n] for n in (2, 4, 1, 0, 3)]
    budget = sum(Path(t["path"]).stat().st_size for t in (tracks[2], tracks[1]))
    flags.update(recovery_limit_mode=mode, recovery_max_file_count=2, recovery_max_bytes=budget)
    plan = preview(service, tracks=order)
    assert plan["selection_count"] == 5 and plan["write_count"] == 2 and plan["left_out_count"] == 1
    assert plan["deferred_count"] == 2 and plan["backup_bytes"] == budget
    assert "2 songs of your selection" in plan["limit_note"]
    assert plan["limit_setting"] == "recovery_max_" + (
        "file_count" if mode == "file_count" else "bytes"
    )
    done = apply(service, plan)
    assert done["written"] == 2 and done["deferred_count"] == 2
    page = service.invoke(
        TAG_BATCH_ITEMS, {"confirmation_id": done["deferred_id"], "kind": "left_out"}
    )
    assert [row["path"] for row in page["items"]] == [track["path"] for track in order[3:]]
    with pytest.raises(ValueError):
        service.invoke(TAG_BATCH_APPLY, {"confirmation_id": done["deferred_id"]})


def test_full_recovery_folder_refuses_before_planning(finished, monkeypatch):
    service, _, _, _ = finished
    calls = []

    def check(*args, **kwargs):
        calls.append("space")
        raise ValueError("No recovery space.")

    def plan(*args, **kwargs):
        calls.append("plan")
        raise AssertionError

    monkeypatch.setattr(AutomationService, "_recovery_capacity", check)
    monkeypatch.setattr(fill, "plan_chunk", plan)
    job = service.invoke(fill.PREVIEW, {"whole_library": True})
    assert calls == ["space"] and job["status"] == "refused"


def test_more_songs_than_slots_with_only_one_write_still_fits(finished):
    service, tracks, flags, _ = finished
    flags.update(recovery_max_file_count=1)
    plan = preview(service, tracks=[tracks[4], tracks[0]])
    assert plan["write_count"] == 1 and not plan.get("deferred_count")
