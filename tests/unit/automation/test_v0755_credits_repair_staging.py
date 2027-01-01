"""v0.7.55: a credits repair batch never fails on a plan the writer cannot honour.

Example (``library.credits.repair.execute``, 100 MP3s): four files failed
"The staged ID3 copy failed exact COMM:iTunNORM:eng verification", each in its own isolation
round, so after three rounds the remaining files were not written and nothing was. The writer
now stores such values so they read back (``test_v0755_exact_frames``); the preview rehearses
each write in memory, so a write the staged copy would refuse is refused there; and one refused
class costs one isolation round. Synthetic fixtures only.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import COMM, ID3

import beatneat.application.metadata_mutation as mutation_module
import beatneat.audio.id3_writer as id3_writer_module
import beatneat.audio.tag_preservation as preservation_module
from beatneat.application import uat_seed
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.id3_writer import ExactValueError
from beatneat.automation.isolated_writes import (
    MAX_ISOLATION_ROUNDS,
    IsolatedMetadataWriter,
    RoundFailed,
    exact_value_failure_class,
)
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings

ITUNNORM = " 0000009A 00000078 00000165 00000129 000054CE 000054CE 0000203D 00001EBE 00002A44"
KEY = "COMM:iTunNORM:eng"


@pytest.fixture(autouse=True)
def _itunes_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The seed as iTunes tagged it: ID3v2.4, the sound-check value then two NUL bytes."""

    original = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        original(path)
        tags = ID3(path)
        tags.add(cast(Any, COMM)(encoding=0, lang="eng", desc="iTunNORM", text=[ITUNNORM, ""]))
        tags.save(path, v2_version=4)

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)


@contextmanager
def _pre_0754(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A write as 0.7.53 saved ID3v2.3: several values of a frame joined with "/"."""

    replace = id3_writer_module._replace_managed_frames

    def lossy(tags: Any, values: Any) -> None:
        replace(tags, values)
        frame = tags.get(KEY)
        if frame is not None:
            frame.text = ["/".join(frame.text)]

    with monkeypatch.context() as patch:
        patch.setattr(id3_writer_module, "_replace_managed_frames", lossy)
        patch.setattr(preservation_module, "require_preserved", lambda *_a, **_k: None)
        patch.setattr(mutation_module, "journal_tag_before_state_enabled", lambda _s: True)
        yield


def _written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[AutomationService, Path]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-credits-itunnorm")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings({"backup_strategy": "database_history"})
    with _pre_0754(monkeypatch):
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
        )
    service.update_settings({"backup_strategy": "full_file"})
    return service, _target(service, seeded)


def _target(service: AutomationService, seeded: UatSeedResult) -> Path:
    items = service.audit_credits(statuses=["lost", "ok", "unverifiable"])["items"]
    assert items, "the written file is audited"
    return Path(str(items[0]["path"]))


def _comment(path: Path) -> list[str]:
    return [str(text) for text in ID3(path, translate=False).getall("COMM")[0].text]


def _old_encoding(patch: pytest.MonkeyPatch) -> None:
    """The 0.7.54 writer: every frame kept its Latin-1 encoding (the original failure)."""

    patch.setattr(
        id3_writer_module,
        "exact_frame_encoding",
        lambda _key, _values, *, current_encoding, version: int(current_encoding),
    )
    patch.setattr(id3_writer_module, "store_values_exactly", lambda *_args: ())


def test_the_production_case_is_planned_and_written_back_exactly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, target = _written(tmp_path, monkeypatch)
    try:
        assert _comment(target) == [ITUNNORM + "/"]
        audit = service.audit_credits(paths=[target])
        item = audit["items"][0]
        assert item["status"] == "lost", item
        assert item["comparison"]["joined_frames"] == [KEY]
        assert item["not_repaired"] == []

        preview = service.preview_credits_repair(paths=[target])
        assert preview["file_count"] == 1 and preview["refused"] == [], preview
        result = service.execute_credits_repair(
            confirmation_id=str(preview["confirmation_id"]), paths=[target]
        )

        assert result["status"] == "completed", result
        assert _comment(target) == [ITUNNORM, ""]
        assert service.audit_credits(paths=[target], statuses=["ok"])["count"] == 1
    finally:
        service.close()


def test_the_preview_refuses_what_the_staged_copy_would_refuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, target = _written(tmp_path, monkeypatch)
    try:
        before = target.read_bytes()
        with monkeypatch.context() as patch:
            _old_encoding(patch)
            preview = service.preview_credits_repair(paths=[target])
        assert preview["file_count"] == 0
        (refused,) = preview["refused"]
        assert refused["reason"] == "not_writable_staging"
        assert refused["predicted"] is True
        assert refused["field"] == KEY
        assert refused["cause"] == "exact_verification_failed"
        assert preview["refused_by_reason"] == {"not_writable_staging": 1}
        assert target.read_bytes() == before
        assert service.history()["file_transactions"][0]["operation_id"]
    finally:
        service.close()


def test_credits_history_restores_the_exact_tags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from beatneat.application.review_tag_history import recorded

    service, target = _written(tmp_path, monkeypatch)
    try:
        service.update_settings({"backup_strategy": "database_history"})
        before = target.read_bytes()
        plan = service.preview_credits_repair(paths=[target])
        result = service.execute_credits_repair(
            confirmation_id=plan["confirmation_id"], paths=[target]
        )
        operation = result["undo"]["operation_id"]
        assert recorded(service.session_factory, [operation]) == {operation}
        assert plan["undo"]["available"] and result["undo"]["available"]
        assert not result["backup_retained"] and target.read_bytes() != before
        service.undo_credits_repair(operation)
        assert target.read_bytes() == before
        assert not recorded(service.session_factory, [operation])
    finally:
        service.close()


def test_without_the_rehearsal_execute_finds_it_and_isolates_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The setting off reproduces the original symptom for one file: refused at staging."""

    service, target = _written(tmp_path, monkeypatch)
    try:
        service.update_settings({"rehearse_tag_writes": False})
        before = target.read_bytes()
        with monkeypatch.context() as patch:
            _old_encoding(patch)
            preview = service.preview_credits_repair(paths=[target])
            assert preview["file_count"] == 1
            result = service.execute_credits_repair(
                confirmation_id=str(preview["confirmation_id"]), paths=[target]
            )
        assert result["status"] == "failed"
        (failed,) = result["failed_files"]
        assert failed["reason"] == "not_writable_staging"
        assert f"exact {KEY} verification" in failed["message"]
        assert target.read_bytes() == before
    finally:
        service.close()


# -- one refused class costs one isolation round ---------------------------------------------


@dataclass(frozen=True)
class _Plan:
    path: Path
    classes: frozenset[str]


class _Writer(IsolatedMetadataWriter):
    """The isolation rounds without the transaction: a plan of a failing class fails its round."""

    def __init__(self, failing: str | None) -> None:
        super().__init__(
            cast(Any, None),
            candidate_prefix="test:",
            record_decision=lambda *_a: None,
            failure_class=exact_value_failure_class,
            plan_classes=lambda plan: plan.classes,
        )
        self.failing = failing
        self.rounds: list[list[str]] = []

    def write(self, files: Any, backup_root: Any, settings: Any, progress: Any, **_: Any) -> Any:
        names = [plan.path.name for plan in files]
        self.rounds.append(names)
        for plan in files:
            if self.failing in plan.classes:
                field = self.failing.partition(":")[2]
                raise RoundFailed(
                    cause=ExactValueError(
                        f"The staged ID3 copy failed exact {field} verification.",
                        field=field,
                        reason="exact_verification_failed",
                    ),
                    plan=plan,
                    recovery_required=False,
                    restored=0,
                    files_in_round=len(files),
                    bulk_operation_id=None,
                    playlist_carry=None,
                    identities={},
                    changed=[],
                )
        return {
            "files": [{"path": str(plan.path)} for plan in files],
            "renames": [],
            "file_operation_ids": [],
            "bulk_operation_id": None,
            "playlist_carry": None,
            "changed": [],
        }


def _plans() -> list[_Plan]:
    itunes = frozenset({f"exact:{KEY}", "exact:TSRC"})
    plans = [_Plan(Path(f"itunes-{index}.mp3"), itunes) for index in range(6)]
    plans += [_Plan(Path(f"good-{index}.mp3"), frozenset({"exact:TSRC"})) for index in range(4)]
    return plans


def test_every_file_of_the_refused_class_leaves_with_the_first_failure() -> None:
    writer = _Writer(f"exact:{KEY}")

    outcome = writer.write_isolating(_plans(), Path("backup"), UserSettings(), None)

    assert len(writer.rounds) == 2
    assert writer.rounds[1] == [f"good-{index}.mp3" for index in range(4)]
    assert [item["path"] for item in outcome.written["files"]] == [
        f"good-{index}.mp3" for index in range(4)
    ]
    details = outcome.failure_details()
    assert details["isolation_rounds"] == 1
    assert details["same_class_excluded_count"] == 5
    reasons = [item["reason"] for item in details["failed_files"]]
    assert reasons == ["not_writable_staging"] + ["same_failure_class"] * 5
    assert details["failed_files"][1]["failure_class"] == f"exact:{KEY}"
    assert "itunes-0.mp3" in details["failed_files"][1]["message"]
    assert outcome.stop is None and details["not_written"] == []


def test_with_the_setting_off_each_failure_takes_its_own_round() -> None:
    writer = _Writer(f"exact:{KEY}")

    outcome = writer.write_isolating(
        _plans(), Path("backup"), UserSettings(isolate_failure_class=False), None
    )

    assert len(writer.rounds) == MAX_ISOLATION_ROUNDS + 1
    assert outcome.written["files"] == []
    assert outcome.stop is not None and outcome.stop["reason"] == "isolation_limit"
    assert len(outcome.not_written) == 6


def test_an_unclassified_failure_isolates_only_its_file() -> None:
    assert exact_value_failure_class(RuntimeError("disk full")) is None
    nested = RuntimeError("wrapped")
    nested.__cause__ = ExactValueError("x", field="TSRC", reason="frame_missing")
    assert exact_value_failure_class(nested) == "exact:TSRC"
