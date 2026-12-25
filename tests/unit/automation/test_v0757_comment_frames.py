"""0.7.57: comment frames earlier writes copied from the ID3v1 trailer are audited and removed.

Until 0.7.56 every write loaded the tag with Mutagen's ``load_v1`` merge and saved the trailer's
comment as a real ``COMM:ID3v1 Comment:eng`` frame. These tests write files the old way (the
rewrite loading the trailer merged in, the preservation check bypassed, as it could not see the
frame), then check that the audit proves which frames a tool write added from the evidence of the
file before the write, that the repair removes exactly those through the metadata transaction
(restoring an emptied trailer comment in the same write when the setting allows), that Undo
restores the files, and that every interface reaches the same operations. Synthetic fixtures only.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import COMM, ID3

import beatneat.audio.id3_writer as id3_writer_module
import beatneat.automation.service as service_module
from beatneat.application import comment_frames, uat_seed
from beatneat.application.credits_audit import credit_files, load_write_journal
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio import tag_preservation
from beatneat.audio.id3_writer import COPIED_V1_COMMENT_KEY, merged_v1_comment
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.db.models import ReviewDecisionModel
from beatneat.domain.identification import (
    COMMENT_FRAMES_PROVIDER,
    TRANSACTION_ONLY_PROVIDERS,
)

COMMENT = "Ripped by EAC 0.99 pb5"


def _set_v1_comment(path: Path, comment: bytes) -> None:
    ID3(path).save(path, v1=2)
    data = bytearray(path.read_bytes())
    start = len(data) - 128 + 97
    data[start : start + 28] = comment.ljust(28, b"\x00")
    path.write_bytes(bytes(data))


def _frame(path: Path) -> list[str] | None:
    frame = ID3(path, translate=False, load_v1=False).get(COPIED_V1_COMMENT_KEY)
    return None if frame is None else [str(text) for text in frame.text]


def _trailer(path: Path) -> str | None:
    return merged_v1_comment(tag_preservation.id3v1_comment(path))


@contextmanager
def _pre_0756(monkeypatch: pytest.MonkeyPatch, *, empty_trailer: bool) -> Iterator[None]:
    """A write as 0.7.54 and 0.7.55 saved it: the tag loaded with the trailer merged in (its
    comment saved as ``COMM:ID3v1 Comment:eng``), unseen by the preservation check;
    ``empty_trailer``: as before 0.7.54, when the rebuilt trailer's comment stayed empty."""

    def merged(path: Path) -> Any:
        return cast(Any, ID3)(path, translate=False)

    with monkeypatch.context() as patch:
        patch.setattr(id3_writer_module, "_load_tags_for_rewrite", merged)
        patch.setattr(tag_preservation, "require_preserved", lambda *_a, **_k: None)
        patch.setattr(service_module, "apply_write_refusal", lambda *_a, **_k: None)
        if empty_trailer:
            patch.setattr(id3_writer_module, "_restore_id3v1_comment", lambda *_a, **_k: None)
        yield


def _written(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    empty_trailer: bool = False,
    own_frame: bool = False,
    keep_backup: bool = False,
    valid_mpeg: bool = False,
    name: str = "frames",
) -> tuple[AutomationService, UatSeedResult, Path]:
    original_writer = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        if valid_mpeg:
            uat_seed._write_synthetic_id3(path, mpeg_frames(layer=3, frames=400, kbps=128))
        else:
            original_writer(path)
        if own_frame:
            tags = ID3(path, translate=False, load_v1=False)
            tags.add(cast(Any, COMM)(encoding=0, lang="eng", desc="ID3v1 Comment", text=[COMMENT]))
            tags.save(path, v1=0, v2_version=3)
        _set_v1_comment(path, COMMENT.encode("latin-1"))

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings({"backup_strategy": "full_file" if keep_backup else "database_history"})
    with _pre_0756(monkeypatch, empty_trailer=empty_trailer):
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
        )
    # The repair keeps its backup, so its Undo can be shown.
    service.update_settings({"backup_strategy": "full_file"})
    history = service.history()["file_transactions"]
    targets = [Path(str(item["target_path"])) for item in history if item.get("target_path")]
    return service, seeded, targets[0] if targets else seeded.source_path


def test_a_frame_a_write_copied_is_proven_and_removed_and_undo_restores_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, target = _written(tmp_path, monkeypatch)
    try:
        assert _frame(target) == [COMMENT]
        assert _trailer(target) == COMMENT
        written = target.read_bytes()

        audit = service.audit_comment_frames()

        assert audit["count"] == 1, audit
        item = audit["items"][0]
        assert item["status"] == "copied" and item["repairable"] is True
        assert item["evidence"]["kind"] == "journal_before_state"
        assert item["evidence"]["frame_present"] is False
        assert item["evidence"]["trailer_merged_capture"] is True
        assert item["planned"] == {
            "remove_frame": COPIED_V1_COMMENT_KEY,
            "value": COMMENT,
            "restore_trailer_comment": None,
        }
        assert audit["summary"]["repairable"] == 1

        preview = service.preview_comment_frames_repair(paths=[target])
        assert preview["file_count"] == 1 and preview["refused"] == [], json.dumps(
            preview, default=str
        )
        with pytest.raises(ValueError, match="changed since the preview"):
            service.execute_comment_frames_repair(confirmation_id="stale", paths=[target])
        result = service.execute_comment_frames_repair(
            confirmation_id=str(preview["confirmation_id"]), paths=[target]
        )

        assert result["status"] == "completed", result
        assert _frame(target) is None
        assert _trailer(target) == COMMENT
        assert (
            service.audit_comment_frames(paths=[target], statuses=list(comment_frames.STATUSES))[
                "count"
            ]
            == 0
        )
        with service.session_factory() as session:
            providers = {row.provider for row in session.query(ReviewDecisionModel).all()}
        assert COMMENT_FRAMES_PROVIDER in providers
        assert COMMENT_FRAMES_PROVIDER in TRANSACTION_ONLY_PROVIDERS
        with pytest.raises(ValueError, match="not a comment-frame repair"):
            service.undo_comment_frames_repair(
                str(service.history()["file_transactions"][-1]["operation_id"])
            )

        undo = service.undo_comment_frames_repair(str(result["undo"]["operation_id"]))
        assert undo["restored_count"] == 1
        assert target.read_bytes() == written
    finally:
        service.close()


def test_saved_duplicate_exclusion_survives_a_verified_tag_only_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seeded, target = _written(tmp_path, monkeypatch, valid_mpeg=True)
    try:
        other = seeded.media_directory / "Other Copies" / target.name
        other.parent.mkdir()
        shutil.copyfile(target, other)
        service.scan(roots=[seeded.media_directory])
        assert service.audit_duplicate_copies(patterns="compare")["matching"] == 1
        marked = service.remember_duplicate_exclusion(paths=[target, other])
        assert marked["bases"] == ["inventory_audio", "inventory_audio"]

        before = target.read_bytes()
        preview = service.preview_comment_frames_repair(paths=[target])
        service.execute_comment_frames_repair(
            confirmation_id=str(preview["confirmation_id"]), paths=[target]
        )
        assert target.read_bytes() != before
        assert service.audit_duplicate_copies(patterns="compare")["matching"] == 0
        assert service.remember_duplicate_exclusion(paths=[target, other])["id"] == marked["id"]
        service.forget_duplicate_exclusion(exclusion_id=marked["id"])
        assert service.audit_duplicate_copies(patterns="compare")["matching"] == 1
    finally:
        service.close()


@pytest.mark.parametrize("restore", [True, False])
def test_an_emptied_trailer_comment_is_put_back_with_the_removal_or_the_frame_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore: bool
) -> None:
    service, _seeded, target = _written(tmp_path, monkeypatch, empty_trailer=True)
    try:
        service.update_settings({"comment_frames_restore_trailer": restore})
        assert _frame(target) == [COMMENT]
        assert _trailer(target) is None

        item = service.audit_comment_frames()["items"][0]

        assert item["status"] == "copied"
        if not restore:
            assert item["repairable"] is False
            assert item["not_repaired"] == ["trailer_comment_emptied"]
            assert "only copy" in item["reasons"][0]["message"]
            preview = service.preview_comment_frames_repair(paths=[target])
            assert preview["file_count"] == 0
            assert preview["refused"][0]["reason"] == "trailer_comment_emptied"
            return
        assert item["planned"]["restore_trailer_comment"] == COMMENT
        preview = service.preview_comment_frames_repair(paths=[target])
        assert preview["trailer_comments_restored"] == 1
        result = service.execute_comment_frames_repair(
            confirmation_id=str(preview["confirmation_id"]), paths=[target]
        )
        assert result["status"] == "completed", result
        assert _frame(target) is None
        assert _trailer(target) == COMMENT
    finally:
        service.close()


@pytest.mark.parametrize("keep_backup", [True, False])
def test_a_frame_the_file_already_had_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keep_backup: bool
) -> None:
    service, _seeded, target = _written(
        tmp_path, monkeypatch, own_frame=True, keep_backup=keep_backup, name="own"
    )
    try:
        assert _frame(target) == [COMMENT]
        audit = service.audit_comment_frames(statuses=list(comment_frames.STATUSES))
        [item] = audit["items"]
        if keep_backup:
            # The journaled tags list it (ambiguous); the retained backup shows it exactly.
            assert item["status"] == "already_present"
            assert item["evidence"]["kind"] == "retained_backup"
            assert item["evidence"]["frame_present"] is True
        else:
            assert (item["status"], item["reason"]) == ("unproven", "ambiguous_evidence")
        assert service.preview_comment_frames_repair(paths=[target])["file_count"] == 0
    finally:
        service.close()


def test_journaled_tags_prove_only_absence_and_only_when_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, target = _written(tmp_path, monkeypatch, name="v1")
    try:
        factory = service.session_factory
        [audited] = credit_files(factory, load_write_journal(factory), paths=[target])
        write = audited.chain[0]
        assert write.before_state is not None
        frame_item = list(tag_preservation.copied_v1_comment_item(COMMENT))

        def with_state(**changes: Any) -> Any:
            state = {**write.before_state, **changes}
            chain = [
                dataclasses.replace(write, before_state_text=json.dumps(state)),
                *audited.chain[1:],
            ]
            return dataclasses.replace(audited, chain=chain)

        # Journaled tags listing the frame may come from a capture that merged the trailer in.
        merged = with_state(items=[*write.before_state["items"], [*frame_item, None]])
        item = comment_frames.audit_file(merged, copies_by_size={})
        assert isinstance(item, comment_frames.CommentFrameItem)
        assert (item.status, item.reason) == ("unproven", "ambiguous_evidence")

        # Journaled tags without the frame prove the file had none (a merged view lists it).
        absent = with_state()
        item = comment_frames.audit_file(absent, copies_by_size={})
        assert isinstance(item, comment_frames.CommentFrameItem) and item.status == "copied"

        # Items the size bound left out: absence is not proven.
        omitted = with_state(omitted=3)
        item = comment_frames.audit_file(omitted, copies_by_size={})
        assert isinstance(item, comment_frames.CommentFrameItem)
        assert (item.status, item.reason) == ("unproven", "no_evidence")
    finally:
        service.close()


def test_a_file_changed_since_the_write_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, target = _written(tmp_path, monkeypatch, name="changed")
    try:
        with target.open("ab") as stream:
            stream.write(b"\x00")
        # 0.9.9: nobody knows the change until a scan has seen it. Then it is somebody's own.
        for status in ("changed_since_scan", "changed_since_write"):
            audit = service.audit_comment_frames()
            assert [item["status"] for item in audit["items"]] == [status]
            preview = service.preview_comment_frames_repair(paths=[target])
            assert preview["file_count"] == 0
            assert preview["refused"][0]["status"] == status
            service.scan(selected_files=[target])
    finally:
        service.close()


@pytest.mark.allow_loopback
def test_every_interface_reaches_the_same_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import anyio
    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server

    service, _seeded, target = _written(tmp_path, monkeypatch, name="interfaces")
    try:
        direct = service.audit_comment_frames(paths=[target])["items"]
        generic = service.invoke("library.comment_frames.audit", {"paths": [str(target)]})["items"]
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            headers = {"Authorization": "Bearer test-token"}
            http = client.post(
                "/v1/library/comment-frames/audit", json={"paths": [str(target)]}, headers=headers
            ).json()["items"]
            preview = client.post(
                "/v1/library/comment-frames/repair/preview",
                json={"paths": [str(target)]},
                headers=headers,
            ).json()
            refused = client.post(
                "/v1/library/comment-frames/repair/execute",
                json={"paths": [str(target)], "confirmation_id": "stale"},
                headers=headers,
            )
            missing = client.post(
                "/v1/library/comment-frames/repair/execute",
                json={"paths": [str(target)]},
                headers=headers,
            )
        server = create_mcp_server(service)

        async def call() -> Any:
            return await server.call_tool("library_comment_frames_audit", {"paths": [str(target)]})

        mcp = anyio.run(call)
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}

        assert [item["status"] for item in direct] == ["copied"]
        assert [item["status"] for item in generic] == ["copied"]
        assert [item["status"] for item in http] == ["copied"]
        assert preview["file_count"] == 1
        assert refused.status_code == 400 and missing.status_code == 400
        assert "copied" in json.dumps(mcp.structured_content or {}, default=str)
        assert {
            "library.comment_frames.audit",
            "library.comment_frames.repair.preview",
            "library.comment_frames.repair.execute",
            "library.comment_frames.repair.undo",
        } <= set(catalog)
        assert catalog["library.comment_frames.audit"]["mutates_media"] is False
        assert catalog["library.comment_frames.repair.execute"]["mutates_media"] is True
        assert catalog["library.comment_frames.repair.execute"]["confirmation"] == "preview_id"
        assert _frame(target) == [COMMENT]
    finally:
        service.close()
