"""0.9.10: the window beside a running server approves and applies in one go also when the Apply
needs several parts: one question for the approvals, one for the Apply, one Undo."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from shutil import copyfile
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject
from tests.unit.automation.test_v0861_repair_on_apply import _seeded
from tests.unit.automation.test_v0910_apply_parts import BOTH

from beatneat.automation import review_runs
from beatneat.automation.approval_batch import ApprovalBatchTrack
from beatneat.automation.service import AutomationService
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.ui import server_review_apply
from beatneat.ui.server_review_apply import ServerReviewApply
from beatneat.ui.write_confirmation import WriteConfirmationSpec


class _Server:
    """The writer as a window reaches it: each request and each answer goes through JSON."""

    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.answers: dict[str, Callable[[dict[str, Any]], object]] = {}

    def review_request_blocker(self) -> str:
        return ""

    def call(self, operation: str, arguments: dict[str, Any], **_options: Any) -> dict[str, Any]:
        answer = self.service.invoke(operation, json.loads(json.dumps(arguments)))
        sent: dict[str, Any] = json.loads(json.dumps(answer))
        if change := self.answers.get(operation):
            change(sent)
        return sent

    run_operation = call


class _Beside(QObject):
    """A window whose database another program writes, and what it asks."""

    def __init__(self, server: _Server, monkeypatch: pytest.MonkeyPatch, *, yes: int = 2) -> None:
        super().__init__()
        self._safe_mode = False
        self.questions: list[WriteConfirmationSpec] = []
        for name in ("review_page", "status_label", "tools_wiring", "writer_lease_controller"):
            setattr(self, name, Mock())
        self.review_page.review_progress.busy = False
        self.writer_lease_controller.connect_tool_server.return_value = server

        def confirm(_window: object, spec: WriteConfirmationSpec, **_options: Any) -> bool:
            self.questions.append(spec)
            return len(self.questions) <= yes

        monkeypatch.setattr(server_review_apply, "confirm_write", confirm)

    def register_tool_job(self, _job: object) -> None:
        pass

    def apply(self, qtbot: Any, songs: list[tuple[Path, str]]) -> str:
        presenter = ServerReviewApply(self)  # type: ignore[arg-type]
        presenter.start(
            tuple(songs),
            approvals=tuple(
                ApprovalBatchTrack(path=path, candidate_id=candidate, needs_approval=True)
                for path, candidate in songs
            ),
            still_reviewed=lambda: True,
            still_apply_scope=lambda: True,
        )
        qtbot.waitUntil(lambda: not presenter.busy(), timeout=1_200_000)
        said: str = self.status_label.setText.call_args.args[0]
        return said


def _library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int, strategy: str
) -> tuple[AutomationService, list[tuple[Path, str]]]:
    """``count`` songs with a proposal each, none approved. An Apply renames them."""

    with monkeypatch.context() as patch:
        patch.setattr(AutomationService, "approve", lambda *_a, **_k: None)
        seeded, service = _seeded(
            tmp_path,
            "server-parts",
            backup_strategy=strategy,
            path_update_mode="standardized",
            naming_template="Albums/{title}.mp3",
        )
    paths = [seeded.source_path.with_name(f"song{number}.mp3") for number in range(count)]
    for path in paths:
        copyfile(seeded.source_path, path)
    service.scan(selected_files=paths)
    songs = []
    with service.session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        for number, path in enumerate(paths):
            proposal = CandidateProposal(
                provider="musicbrainz",
                provider_recording_id="12345678-1234-4234-9234-1234567890ab",
                provider_release_id=None,
                title=f"Tune {number}",
                artist="Synthetic Artist",
                album="Synthetic Repairs",
                release_group_id=None,
                release_date=None,
                original_release_date=None,
                edition=None,
                source_url=None,
                confidence_score=0.95,
                rank=1,
                query_summary="Synthetic candidate.",
                retrieved_at=datetime.now(UTC),
            )
            songs.append((path, str(review.replace_candidates(path, (proposal,))[0].id)))
    return service, songs


# These are end-to-end correctness checks, not performance targets. On Windows
# under coverage the 300-song run can reach the default 180 s limit during
# journaled Undo. Keep the normal limit at 80 and allow the larger runs to
# finish both the server write (up to 20 minutes at 1,001) and exact Undo.
@BOTH
@pytest.mark.parametrize(
    "count",
    [
        80,
        pytest.param(300, marks=pytest.mark.timeout(600)),
        pytest.param(1_001, marks=pytest.mark.timeout(1_800)),
    ],
)
def test_new_approvals_and_an_apply_in_parts(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int, strategy: str
) -> None:
    service, songs = _library(tmp_path, monkeypatch, count, strategy)
    with closing(service):
        playlist = songs[0][0].parent / "All.m3u8"
        if count == 80:  # their lines in one playlist are more than one journal holds
            playlist.write_text("\n".join(path.name for path, _id in songs), encoding="utf-8")
        before = {path: path.read_bytes() for path, _id in songs}
        window = _Beside(_Server(service), monkeypatch)
        said = window.apply(qtbot, songs)
        assert f"{count:,} of {count:,} written" in said, said
        approve, apply = window.questions
        assert approve.confirm_label == "Approve" and apply.confirm_label == "Apply changes"
        assert f"Write tags for {count:,} of {count:,} songs" in apply.summary
        assert not any(path.exists() for path in before)
        if count == 80:
            places = playlist.read_text(encoding="utf-8").splitlines()
            assert len(places) == 80 and all((playlist.parent / one).is_file() for one in places)
        entries = service.invoke("history.activity", {"limit": 20})["entries"]
        (entry,) = [each for each in entries if each["undo_operation"] == "review.bulk_undo"]
        service.undo_bulk_review_apply(entry["undo_operation_id"])
        assert {path: path.read_bytes() for path in before} == before


@pytest.mark.parametrize("case", ["changed", "older server", "declined", "left out"])
def test_only_the_recorded_approvals_are_applied(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    monkeypatch.setattr(review_runs, "PART_SIZE", 2)
    service, songs = _library(tmp_path, monkeypatch, 5, "full_file")
    server = _Server(service)
    first = songs[0][0]

    with closing(service):
        before = {path: path.read_bytes() for path, _id in songs}
        if case == "changed":  # another window decides anew in between
            server.answers["review.approvals.batch.record"] = lambda _answer: service.approve(
                *songs[0]
            )
        if case == "older server":
            server.answers["review.apply.bulk_preview"] = lambda answer: answer["choice"].pop(
                "approvals"
            )
        if case == "left out":
            server.answers["review.approvals.batch.record"] = lambda _answer: first.unlink()
        window = _Beside(server, monkeypatch, yes=1 if case == "declined" else 2)
        said = window.apply(qtbot, songs)
        if case == "left out":
            assert "4 of 5 written" in said
            assert [row.after for row in window.questions[1].rows if row.track == first.name]
            return
        assert said.split(" · ")[-1].startswith("Approved. ")
        assert len(window.questions) == (2 if case == "declined" else 1)
        assert {path: path.read_bytes() for path in before} == before
        if case == "changed":
            assert "A recorded approval or its file changed. Review it again." in said
        if case == "older server":
            assert "did not supply a complete Review confirmation" in said
