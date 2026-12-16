"""Browser Review reports what a confirmed Bulk Apply actually kept at Pause or Cancel."""

from dataclasses import replace
from typing import Any
from uuid import UUID

import pytest

from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
from beatneat.automation.browser_review.app import _apply_job_summary, packaged_assets
from beatneat.automation.browser_review.apply_authority import ApplyAuthority
from beatneat.automation.browser_review.sessions import JOBS
from beatneat.db.review_repository import IdentificationReviewRepository

from ..test_v0861_repair_on_apply import _second_track
from .conftest import BOUND, Review
from .test_v0862_apply_authority import session


@pytest.mark.allow_loopback  # the in-process review fixture's asyncio socket pair on Windows
@pytest.mark.parametrize("action", ["pause", "cancel"])
@pytest.mark.parametrize("playlist", [False, True], ids=["independent", "shared-playlist"])
def test_browser_stop_after_first_write(
    review: Review, monkeypatch: pytest.MonkeyPatch, action: str, playlist: bool
) -> None:
    service, seed, runtime = review.service, review.seeded, review.runtime
    review.settings(
        browser_review_job_controls=True,
        backup_strategy="full_file",
        path_update_mode="standardized" if playlist else "keep_current",
        naming_template="Sorted/{title}.mp3",
    )
    service.approve(seed.source_path, seed.candidate_id)
    tracks = [
        seed.source_path,
        _second_track(service, seed, "second.mp3", "Two")[0],
        _second_track(service, seed, "third.mp3", "Three")[0],
    ]
    before = {path: path.read_bytes() for path in tracks}
    if playlist:
        shared = seed.media_directory / "Set.m3u8"
        shared.write_text("#EXTM3U\n" + "\n".join(p.name for p in tracks) + "\n", encoding="utf-8")
        before[shared] = shared.read_bytes()
    refs = []
    with service.session_factory() as db:
        queue = IdentificationReviewRepository(db)
        for path in tracks:
            row = queue.get_queue_item(path)
            assert row is not None
            refs.append(runtime.refs.row(row.inventory_record_id))
    authority = ApplyAuthority((UUID(int=1), 0), 1, "no_check", 1800, 900)
    flow = runtime.apply
    monkeypatch.setattr(flow, "_current", lambda _: (service._settings(), authority))
    tab = session()
    tab = replace(tab, permissions=tab.permissions | {JOBS})
    preview = flow.preview(tab, refs)
    assert any(row["playlists"] for row in preview["rows"]) is playlist
    ref = preview["preview"]
    assert flow.begin_verification(tab, ref) is None
    grant = flow.grant(tab, ref)
    assert grant is not None

    # The test writer runs synchronously. Click just after the first durable file commit.
    record = BulkMetadataMutationExecutor._record

    def stop_after_first(executor: Any, operation_id: str, event: str, payload: Any, **kw: Any):
        recorded = record(executor, operation_id, event, payload, **kw)
        if event == "MEMBER_COMMITTED" and payload["member_index"] == 0:
            (job,) = runtime.jobs(tab)["jobs"]
            assert job["controls"][action]
            runtime.control_job(tab, BOUND.addresses[0], job["ref"], action, confirmed=True)
        return recorded

    monkeypatch.setattr(BulkMetadataMutationExecutor, "_record", stop_after_first)
    state, run_id = flow.confirm(tab, ref, grant, retire_originals=preview["retire_originals"])
    assert state == "recorded" and run_id
    run = service.operation_runs.document(run_id)
    assert run["status"] == ("paused" if action == "pause" else "cancelled"), run.get("error")
    changed = {
        path for path, data in before.items() if not path.exists() or path.read_bytes() != data
    }
    assert changed == (set() if playlist else {tracks[0]})
    (listed,) = runtime.jobs(tab)["jobs"]
    detail = runtime.job(tab, listed["ref"])["job"]
    assert detail == listed
    assert detail["status"] == run["status"]
    assert all(path.name not in str(detail) for path in tracks)
    assert run["result"]["operation_id"] not in str(detail)
    assert not runtime.jobs(session("another"))["jobs"]
    message = detail["apply_message"]
    assert "before any tags" not in message
    if playlist:
        assert "playlist" in message and "put back" in message
        assert detail["done"] == 0 and detail["percent"] == 0
    else:
        assert "Stopped after 1 of 3 files" in message and "Undo in Activity" in message
        assert detail["done"] == 1 and detail["percent"] == 33.3
    assert detail["total"] == 3
    if action == "pause":
        assert detail["continue_in_desktop"] and not detail["controls"]["continue"]
        cancelled = runtime.control_job(
            tab, BOUND.addresses[0], listed["ref"], "cancel", confirmed=True
        )
        assert cancelled["job"]["status"] == "cancelled"
        assert cancelled["job"]["apply_message"] == message
        assert runtime.job(tab, listed["ref"])["job"] == cancelled["job"]


@pytest.mark.parametrize("status", ["paused", "cancelled"])
def test_browser_stop_before_writing_tags(status: str) -> None:
    for result in (None, {"cancelled": True, "media_changed": False}, {"stopped": {"kept": []}}):
        summary = _apply_job_summary({"result": result}, status)
        assert summary["apply_message"].startswith(f"{status.capitalize()} before any tags")


@pytest.mark.parametrize("result", [None, {"stopped": {"kept": None}}])
def test_browser_stop_without_receipt_never_treats_progress_as_a_write(result: object) -> None:
    document = {"progress": {"done": 1, "total": 3}, "result": result}
    summary = _apply_job_summary(document, "cancelled")
    assert "before any tags" not in summary["apply_message"]
    assert "Activity" in summary["apply_message"] and summary["done"] is None


def test_browser_apply_cancel_question_warns_of_shared_playlist_rollback() -> None:
    script = packaged_assets()["review.js"].data.decode("utf-8")
    question = script.split("async function controlJob(", 1)[1].split("Cancel job", 1)[0]
    assert "apply_reference" in question and "playlist" in question and "put back" in question
