"""Review in a browser's bulk decisions, job controls, covers and update feed (0.8.62)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from beatneat.automation.browser_review import app as app_module
from beatneat.automation.runs import BROWSER_APPLY, OUTCOME_MESSAGES, OperationRunManager
from beatneat.db.models import ReviewDecisionModel

from .conftest import Review

pytestmark = pytest.mark.allow_loopback


def _decisions(review: Review) -> int:
    with review.service.session_factory() as session:
        return int(session.scalar(select(func.count(ReviewDecisionModel.sequence))) or 0)


def _row(review: Review, cookie: str, proof: str) -> dict[str, Any]:
    rows = review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"]
    assert rows
    return rows[0]


def test_bulk_keep_as_is_shows_the_list_then_records_one_transaction(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
    before = _decisions(review)
    preview = review.post(
        "/review/api/bulk/preview", {"action": "keep", "refs": [row["ref"]]}, cookie, proof
    )
    assert preview.status_code == 200, preview.text
    document = preview.json()
    assert document["count"] == 1 and document["rows"][0]["ref"] == row["ref"]
    assert "path" not in json.dumps(document)
    assert _decisions(review) == before  # a preview records nothing
    done = review.post("/review/api/bulk/commit", {"token": document["token"]}, cookie, proof)
    assert done.status_code == 200, done.text
    assert done.json() == {"result": "kept", "count": 1, "refs": [row["ref"]]}
    assert _decisions(review) == before + 1
    again = review.post("/review/api/bulk/commit", {"token": document["token"]}, cookie, proof)
    assert again.status_code == 409


def test_bulk_approve_uses_the_shared_batch_preflight(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
    before = _decisions(review)
    preview = review.post(
        "/review/api/bulk/preview", {"action": "approve", "refs": [row["ref"]]}, cookie, proof
    ).json()
    done = review.post("/review/api/bulk/commit", {"token": preview["token"]}, cookie, proof)
    assert done.status_code == 200, done.text
    assert done.json()["result"] == "approved"
    assert _decisions(review) == before + 1


def test_a_bulk_selection_is_bounded_and_explicit(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
    for refs in ([], [row["ref"]] * 2, [f"r{n}" for n in range(51)], "all"):
        response = review.post(
            "/review/api/bulk/preview", {"action": "keep", "refs": refs}, cookie, proof
        )
        assert response.status_code in {400, 410}
    stale = review.post(
        "/review/api/bulk/preview", {"action": "keep", "refs": ["r-unknown"]}, cookie, proof
    )
    assert stale.status_code == 410


def test_a_row_that_changes_after_the_bulk_preview_stops_the_whole_batch(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
    preview = review.post(
        "/review/api/bulk/preview", {"action": "keep", "refs": [row["ref"]]}, cookie, proof
    ).json()
    item = review.runtime.model.item(review.runtime.refs.row_id(row["ref"]))
    assert item is not None
    review.service.approve(review.seeded.source_path, item.top_candidate_id)
    before = _decisions(review)
    late = review.post("/review/api/bulk/commit", {"token": preview["token"]}, cookie, proof)
    assert late.status_code == 409
    assert late.json()["error"] == "review_changed"
    assert _decisions(review) == before


def test_bulk_skip_is_the_tab_own_list(review: Review) -> None:
    review.settings(browser_review_mode="view_only")
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
    preview = review.post(
        "/review/api/bulk/preview", {"action": "skip", "refs": [row["ref"]]}, cookie, proof
    ).json()
    done = review.post("/review/api/bulk/commit", {"token": preview["token"]}, cookie, proof)
    assert done.json()["result"] == "skipped"
    skipped = review.get("/review/api/queue?state=skipped", cookie, proof).json()
    assert [item["ref"] for item in skipped["rows"]] == [row["ref"]]
    refused = review.post(
        "/review/api/bulk/preview", {"action": "keep", "refs": [row["ref"]]}, cookie, proof
    )
    assert refused.status_code == 403


class FakeRuns:
    """A run registry double whose controls are the real registry's (run specs, 0.8.61's
    Pause, Continue and Cancel) and whose control answers carry ``outcome`` and ``message``."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.runs = {
            "run-audit": self._document("run-audit", "library.lossy_origin.audit", "running"),
            "run-paused": self._document("run-paused", "library.lossy_origin.audit", "paused"),
            "run-auto": self._document("run-auto", "library.full_auto.execute", "paused"),
            "run-gate": {
                **self._document("run-gate", "library.lossy_origin.audit", "paused"),
                "stop_reason": "gate_failed",
            },
        }

    @staticmethod
    def _document(run_id: str, operation: str, status: str) -> dict[str, Any]:
        controls = OperationRunManager._controls(None, operation, status)  # type: ignore[arg-type]
        return {
            "run_id": run_id,
            "operation": operation,
            "status": status,
            "stop_reason": None,
            "progress": {"percent": 37.5, "done": 375, "total": 1000, "eta_seconds": 90},
            "controls": controls,
        }

    def list_runs(self, *, status: str | None = None, limit: int = 50, **_: Any) -> dict[str, Any]:
        active = status == "active"
        runs = [
            document
            for document in self.runs.values()
            if (document["status"] in {"queued", "running", "paused"}) == active
        ]
        return {"runs": runs[:limit]}

    def document(self, run_id: str, **_: Any) -> dict[str, Any]:
        return self.runs[run_id]

    def pause(self, run_id: str) -> dict[str, Any]:
        self.calls.append(("pause", run_id, None))
        return {
            **self.runs[run_id],
            "outcome": "requested",
            "message": OUTCOME_MESSAGES["pause_requested"],
        }

    def cancel(self, run_id: str, **_: Any) -> dict[str, Any]:
        self.calls.append(("cancel", run_id, None))
        return {
            **self.runs[run_id],
            "outcome": "requested",
            "message": OUTCOME_MESSAGES["cancel_requested"],
        }

    def stop(self, *_args: Any, **_kwargs: Any) -> None:
        """The service's close stops its registry."""

    def resume(self, run_id: str, overrides: Any = None, **_: Any) -> dict[str, Any]:
        self.calls.append(("resume", run_id, overrides))
        return self.runs[run_id]


def _jobs(review: Review, cookie: str, proof: str) -> dict[str, dict[str, Any]]:
    listed = review.get("/review/api/jobs", cookie, proof).json()["jobs"]
    return {job["title"] + ":" + job["status"] + ":" + job["ref"]: job for job in listed}


def test_jobs_are_view_only_until_job_controls_are_on(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = FakeRuns()
    monkeypatch.setattr(review.service, "operation_runs", runs, raising=False)
    cookie, proof = review.sign_in()
    jobs = review.get("/review/api/jobs", cookie, proof).json()
    assert jobs["controls"] is False
    for job in jobs["jobs"]:
        assert job["view_only"] is True
        assert not any(job["controls"].values())
        assert "run-" not in job["ref"]
    ref = jobs["jobs"][0]["ref"]
    refused = review.post(f"/review/api/jobs/{ref}/control", {"action": "pause"}, cookie, proof)
    assert refused.status_code == 403
    assert runs.calls == []


def test_pause_and_continue_follow_each_run_and_stop_is_pause(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = FakeRuns()
    monkeypatch.setattr(review.service, "operation_runs", runs, raising=False)
    review.settings(browser_review_job_controls=True)
    cookie, proof = review.sign_in()
    listed = review.get("/review/api/jobs", cookie, proof).json()["jobs"]
    by_id = {review.runtime.refs.run_id(job["ref"]): job for job in listed}
    running = by_id["run-audit"]
    assert running["percent"] == 37.5 and running["total"] == 1000 and running["eta_seconds"] == 90
    # 0.8.61's shared controls: Pause, Continue and Cancel, never Stop.
    assert running["controls"] == {"pause": True, "continue": False, "cancel": True}
    assert by_id["run-paused"]["controls"] == {"pause": False, "continue": True, "cancel": True}
    # A run that needs a new confirmation to continue is sent to the desktop.
    assert by_id["run-auto"]["controls"]["continue"] is False
    assert by_id["run-auto"]["continue_in_desktop"] is True
    assert by_id["run-gate"]["controls"]["continue"] is False
    assert by_id["run-gate"]["continue_in_desktop"] is True

    def control(run_id: str, body: dict[str, Any]) -> Any:
        return review.post(f"/review/api/jobs/{by_id[run_id]['ref']}/control", body, cookie, proof)

    paused = control("run-audit", {"action": "pause"})
    assert paused.status_code == 200
    # The shared answer says what the request did, in plain words.
    assert paused.json()["outcome"] == "requested"
    assert paused.json()["message"] == OUTCOME_MESSAGES["pause_requested"]
    # The earlier "stop" is a deprecated alias of Pause: it keeps the progress, asks nothing
    # and never cancels the run.
    assert control("run-audit", {"action": "stop"}).status_code == 200
    for refused in ("restart", ""):
        answer = control("run-audit", {"action": refused})
        assert answer.status_code == 400 and answer.json()["error"] == "action"
    unconfirmed = control("run-audit", {"action": "cancel"})
    assert unconfirmed.status_code == 400 and unconfirmed.json()["error"] == "confirm_cancel"
    assert control("run-paused", {"action": "continue"}).status_code == 200
    desktop = control("run-auto", {"action": "continue"})
    assert desktop.status_code == 409 and desktop.json()["error"] == "desktop_confirmation"
    assert control("run-gate", {"action": "continue"}).status_code == 409
    assert runs.calls == [
        ("pause", "run-audit", None),
        ("pause", "run-audit", None),
        ("resume", "run-paused", None),
    ]


def test_shared_cancel_discards_progress_only_after_confirmation(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = FakeRuns()
    controls = runs.runs["run-audit"]["controls"]
    controls["labels"]["cancel"] = "Glimble"
    controls["cancel"] = True
    monkeypatch.setattr(review.service, "operation_runs", runs, raising=False)
    review.settings(browser_review_job_controls=True)
    cookie, proof = review.sign_in()
    ref = review.runtime.refs.run("run-audit")
    job = review.get(f"/review/api/jobs/{ref}", cookie, proof).json()["job"]
    assert job["controls"]["cancel"] is True
    route = f"/review/api/jobs/{ref}/control"
    refused = review.post(route, {"action": "cancel"}, cookie, proof)
    assert refused.status_code == 400 and refused.json()["error"] == "confirm_cancel"
    assert runs.calls == []
    result = review.post(route, {"action": "cancel", "confirmed": True}, cookie, proof)
    assert result.status_code == 200
    assert result.json()["message"] == OUTCOME_MESSAGES["cancel_requested"]
    assert runs.calls == [("cancel", "run-audit", None)]


def _apply_document(status: str, *, done: int = 0) -> dict[str, Any]:
    """A browser Apply run as the shared registry documents it (0.8.61 controls)."""

    operation = "review.apply.bulk_execute"
    return {
        "run_id": "b" * 32,
        "operation": operation,
        "status": status,
        "transport": BROWSER_APPLY,
        "stop_reason": None,
        "progress": {"percent": 50.0, "done": done, "total": 4, "eta_seconds": 30},
        "controls": OperationRunManager._controls(
            None,  # type: ignore[arg-type]
            operation,
            status,
            BROWSER_APPLY,
        ),
    }


def test_a_browser_apply_job_has_the_shared_pause_and_cancel(review: Review) -> None:
    """0.8.62 integration: a browser Apply shows "X of Y tracks done" and the shared Pause and
    Cancel while the checks before its write can stop; it continues only under its original
    consent, and anything needing a new confirmation goes to desktop Review."""

    runtime = review.runtime
    running = runtime._job(_apply_document("running", done=2), True)
    assert running["unit"] == "tracks" and running["done"] == 2 and running["total"] == 4
    assert running["controls"] == {"pause": True, "continue": False, "cancel": True}
    assert running["continue_in_desktop"] is False

    paused = runtime._job(_apply_document("paused"), True)
    assert paused["controls"] == {"pause": False, "continue": False, "cancel": True}
    assert paused["continue_in_desktop"] is True
    assert paused["apply_message"].startswith("Paused before any tags were written.")

    interrupted = runtime._job(_apply_document("interrupted"), True, resumable=True)
    assert interrupted["controls"] == {"pause": False, "continue": True, "cancel": True}
    assert interrupted["continue_in_desktop"] is False

    ended = runtime._job(_apply_document("interrupted"), True, ended=True)
    assert ended["controls"] == {"pause": False, "continue": False, "cancel": False}
    assert ended["continue_in_desktop"] is False
    assert ended["apply_message"].startswith("Cancelled: this Apply does not continue.")

    viewer = runtime._job(_apply_document("running", done=2), False)
    assert not any(viewer["controls"].values())


def test_the_cover_route_is_private_bounded_and_follows_its_setting(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    jpeg = bytes((0xFF, 0xD8, 0xFF, 0xE0)) + b"0" * 32
    asked: list[tuple[int, int]] = []

    def thumbnail(path: Path, size: int, modified: int) -> bytes:
        asked.append((size, modified))
        return jpeg

    monkeypatch.setattr(app_module, "_cover_thumbnail", thumbnail)
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
    response = review.get(f"/review/api/rows/{row['ref']}/cover", cookie, proof)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == jpeg
    assert response.headers["cache-control"] == "no-store"
    stat = review.seeded.source_path.stat()
    assert asked == [(stat.st_size, stat.st_mtime_ns)]
    assert review.get(f"/review/api/rows/{row['ref']}/cover", cookie, None).status_code == 401
    review.settings(browser_review_cover_thumbnails=False)
    assert review.get(f"/review/api/rows/{row['ref']}/cover", cookie, proof).status_code == 404


def test_a_thumbnail_is_a_small_jpeg_of_the_file_own_cover(tmp_path: Path) -> None:
    from mutagen.id3 import APIC, ID3
    from PIL import Image

    from beatneat.audio.synthetic_media import mpeg_frames

    source = tmp_path / "song.mp3"
    source.write_bytes(mpeg_frames(frames=8))
    picture = io.BytesIO()
    Image.new("RGB", (1200, 900), (200, 30, 60)).save(picture, format="JPEG")
    tags = ID3()
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=picture.getvalue()))
    tags.save(source)
    stat = source.stat()
    small = app_module._cover_thumbnail(source, stat.st_size, stat.st_mtime_ns)
    assert small is not None and small[:2] == bytes((0xFF, 0xD8))
    with Image.open(io.BytesIO(small)) as image:
        assert max(image.size) <= app_module.THUMBNAIL_SIDE


def test_a_changed_file_shows_no_thumbnail(review: Review) -> None:
    source = review.seeded.source_path
    stat = source.stat()
    assert app_module._cover_thumbnail(source, stat.st_size + 1, stat.st_mtime_ns) is None


def test_the_update_feed_needs_a_session_and_ends_with_it(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_module, "FEED_SECONDS", 0.5)
    monkeypatch.setattr(app_module, "EVENT_SECONDS", 0.05)
    cookie, proof = review.sign_in()
    assert review.get("/review/api/events", cookie, None).status_code == 401
    response = review.get("/review/api/events", cookie, proof)
    assert response.status_code == 200
    lines = [json.loads(line) for line in response.text.splitlines() if line]
    assert lines[0]["type"] == "revision"
    assert lines[-1]["type"] in {"reconnect", "ended"}
    assert response.headers["cache-control"] == "no-store"
    # The feed is a background read: it never keeps an idle session alive.
    session = next(iter(review.runtime.store._sessions.values()))
    before = session.last_activity
    review.get("/review/api/events", cookie, proof)
    assert session.last_activity == before
