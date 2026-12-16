"""v0.7.56: the credits repair restores the ID3v1 comment an earlier save emptied.

Saves before 0.7.54 rebuilt an MP3's ID3v1 trailer from its ID3v2 frames (Mutagen's
``MakeID3v1``), and no ID3v2 frame mirrors the trailer's comment, so it came back empty; since
0.7.54 every write keeps the source's comment, but an emptied one stayed empty and the credits
audit named it ``id3v1_comment``. Now, when the evidence proves the comment and the file still
has its trailer, the repair writes it back exactly (planner and writer share
``id3_writer.id3v1_comment_refusal``; the staged copy is verified). Synthetic fixtures only.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from mutagen.id3 import ID3

import beatneat.application.metadata_mutation as mutation_module
import beatneat.audio.id3_writer as id3_writer_module
import beatneat.automation.service as service_module
from beatneat.application import uat_seed
from beatneat.application.credits_audit import (
    NOT_REPAIRED_REASONS,
    RepairScope,
    id3v1_comment_plan,
    not_repaired_losses,
    not_repaired_reasons,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio import tag_preservation
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.audio.id3_writer import (
    ExactCredits,
    ExactValueError,
    ManagedID3Values,
    id3v1_comment_refusal,
    stage_id3_copy,
)
from beatneat.audio.tag_preservation import TagItem, TagSnapshot
from beatneat.automation.service import AutomationService

COMMENT = "Ripped by EAC 0.99 pb5"


def _set_v1_comment(path: Path, comment: bytes) -> None:
    """Give ``path`` an ID3v1 trailer (rebuilt by Mutagen) whose comment is ``comment``."""

    ID3(path).save(path, v1=2)
    data = bytearray(path.read_bytes())
    start = len(data) - 128 + 97
    data[start : start + 28] = comment.ljust(28, b"\x00")
    path.write_bytes(bytes(data))


def _v1_comment(path: Path) -> str | None:
    raw = tag_preservation.id3v1_comment(path)
    return None if raw is None else raw.rstrip(b"\x00").decode("latin-1")


def _values(path: Path, exact: ExactCredits | None) -> ManagedID3Values:
    metadata = read_id3_metadata(path)
    return ManagedID3Values(
        title=metadata.title,
        artist="; ".join(metadata.artists) or None,
        album_artist=metadata.album_artist,
        album=metadata.album,
        track_number=metadata.track_number,
        track_total=metadata.track_total,
        disc_number=metadata.disc_number,
        disc_total=metadata.disc_total,
        date=metadata.date,
        genre=metadata.genre,
        exact_credits=exact,
    )


def _mp3(tmp_path: Path, comment: bytes | None) -> Path:
    path = tmp_path / "song.mp3"
    uat_seed._SYNTHETIC_WRITERS["mp3"](path)
    if comment is not None:
        _set_v1_comment(path, comment)
    return path


def test_the_writer_puts_the_restored_comment_into_the_trailer(tmp_path: Path) -> None:
    source = _mp3(tmp_path, b"")
    assert _v1_comment(source) == ""
    staged = tmp_path / ".song.stage.mp3"

    stage_id3_copy(source, staged, _values(source, ExactCredits(id3v1_comment=COMMENT)))

    assert _v1_comment(staged) == COMMENT


def test_a_file_without_a_trailer_is_not_given_one(tmp_path: Path) -> None:
    source = _mp3(tmp_path, None)
    assert tag_preservation.id3v1_comment(source) is None

    with pytest.raises(ExactValueError) as refused:
        stage_id3_copy(
            source, tmp_path / ".s.mp3", _values(source, ExactCredits(id3v1_comment=COMMENT))
        )
    assert (refused.value.field, refused.value.reason) == (
        "ID3v1:comment",
        "id3v1_trailer_missing",
    )


@pytest.mark.parametrize(
    ("text", "refusal"),
    [
        (COMMENT, None),
        ("x" * 30, None),
        ("x" * 31, "id3v1_comment_not_writable"),
        ("   ", "id3v1_comment_not_writable"),
        ("café", None),
        ("☃ snow", "id3v1_comment_not_writable"),
        ("a\x00b", "id3v1_comment_not_writable"),
    ],
)
def test_the_shared_comment_rule(text: str, refusal: str | None) -> None:
    assert id3v1_comment_refusal(text) == refusal


def _snapshot(*, present: bool, comment: str | None) -> TagSnapshot:
    items = []
    if present:
        items.append(TagItem("ID3v1:present", "true", None))
    if comment is not None:
        items.append(TagItem("ID3v1:comment", json.dumps(comment), None))
    return TagSnapshot("id3", tuple(items))


def test_the_planner_restores_it_or_names_why_not() -> None:
    evidence = _snapshot(present=True, comment=COMMENT)
    emptied = _snapshot(present=True, comment=None)
    assert id3v1_comment_plan(evidence, emptied) == (COMMENT, None)
    assert not_repaired_losses(evidence, emptied) == []

    off = RepairScope(restore_id3v1_comment=False)
    assert id3v1_comment_plan(evidence, emptied, off) == (None, "id3v1_comment")
    assert not_repaired_losses(evidence, emptied, off) == ["id3v1_comment"]

    gone = _snapshot(present=False, comment=None)
    assert not_repaired_losses(evidence, gone) == ["id3v1_trailer_missing"]
    long = _snapshot(present=True, comment="y" * 31)
    assert not_repaired_losses(long, emptied) == ["id3v1_comment_not_writable"]
    reasons = not_repaired_reasons(["id3v1_trailer_missing", "unknown_code"])
    assert reasons[0]["message"] == NOT_REPAIRED_REASONS["id3v1_trailer_missing"]
    assert reasons[1] == {
        "code": "unknown_code",
        "message": "A loss the repair does not write back.",
    }


def test_exact_credits_documents_keep_their_earlier_shape() -> None:
    old = ExactCredits(id3_frames=(("TSRC", ("A", "B")),)).document()
    assert "id3v1_comment" not in old
    assert ExactCredits.from_document(old) == ExactCredits(id3_frames=(("TSRC", ("A", "B")),))
    new = ExactCredits(id3v1_comment=COMMENT).document()
    assert ExactCredits.from_document(new).id3v1_comment == COMMENT


@contextmanager
def _pre_0754(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A write as 0.7.53 saved: the rebuilt trailer's comment left empty."""

    with monkeypatch.context() as patch:
        patch.setattr(id3_writer_module, "_restore_id3v1_comment", lambda *_a, **_k: None)
        patch.setattr(tag_preservation, "require_preserved", lambda *_a, **_k: None)
        patch.setattr(mutation_module, "journal_tag_before_state_enabled", lambda _s: True)
        patch.setattr(service_module, "apply_write_refusal", lambda *_a, **_k: None)
        yield


@pytest.mark.parametrize("restore", [True, False])
def test_the_credits_repair_restores_an_emptied_comment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore: bool
) -> None:
    original_writer = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        original_writer(path)
        _set_v1_comment(path, COMMENT.encode("latin-1"))

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v1-comment")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {"backup_strategy": "database_history", "credits_restore_id3v1_comment": restore}
        )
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
        audit = service.audit_credits(statuses=["lost", "ok"])
        item = audit["items"][0]
        target = Path(str(item["path"]))
        assert _v1_comment(target) == ""
        if not restore:
            assert item["status"] == "ok"
            assert item["not_repaired"] == ["id3v1_comment"]
            assert "Restore ID3v1 comments" in item["not_repaired_reasons"][0]["message"]
            return
        assert item["status"] == "lost", item
        assert item["comparison"]["id3v1_comment_lost"] is True
        assert item["planned"]["changes"] == [
            {"field": "ID3v1:comment", "before": [], "after": [COMMENT]}
        ]

        repair = service.preview_credits_repair(paths=[target])
        assert repair["file_count"] == 1 and repair["refused"] == [], json.dumps(
            {k: v for k, v in repair.items() if k != "files"}, default=str
        )
        result = service.execute_credits_repair(
            confirmation_id=str(repair["confirmation_id"]), paths=[target]
        )

        assert result["status"] == "completed", result
        assert _v1_comment(target) == COMMENT
        assert service.audit_credits(paths=[target], statuses=["ok"])["count"] == 1
        service.undo_credits_repair(str(result["undo"]["operation_id"]))
        assert _v1_comment(target) == ""
    finally:
        service.close()
