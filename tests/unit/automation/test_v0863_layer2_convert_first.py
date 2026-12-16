"""0.8.63: "Convert it first, then apply" for MPEG Layer II.

MPEG Layer II audio under an .mp3 name is not damaged, but tags under an .mp3 name are written only
to Layer III audio. When an approved file is MPEG Layer II under .mp3
(``approved_layer_ii_handling``) leaves such a file out and names the conversion (the default), or
converts it first: the Apply preview lists a "Convert first (lossy)" step with the source and target
bit rates under the one confirmation, the conversion runs through ``library.mp2_in_mp3``'s own
transaction (journal, verification, the original in managed recovery), the file is audited again and
its tags are written; Undo of the change and its conversion together puts the original MP2 bytes
back. It converts only while MPEG Layer II under .mp3 is set to Convert to a real MP3 and ffmpeg has
libmp3lame; otherwise the file is left out with that reason. Synthetic files made by ffmpeg.
"""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_review_album_mode import _add_track
from tests.unit.automation.test_v0861_repair_on_apply import _candidate, _library_service
from tests.unit.automation.test_v0863_audit_false_positives import (
    _aac_m4a,
    _cover,
    _layer_ii_under_mp3,
)

from beatneat.application.settings_profile import (
    V0863_LAYER_II_APPLY_PROFILE_FIELDS,
    V0863_PROFILE_FIELDS,
)
from beatneat.application.write_readiness import WriteRefusedError
from beatneat.audio import mp2_conversion
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.domain.apply_damage import layer_ii_hold_reason

needs_lame = pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is not installed")
CONVERT_FIRST = {"approved_layer_ii_handling": "convert_first"}


def _song(tmp_path: Path, name: str = "Synthetic Duo - Synthetic Ballad.mp3") -> Path:
    return _layer_ii_under_mp3(tmp_path / "Music" / name)


def _layer(path: Path) -> tuple[int, int] | None:
    facts = mp2_conversion.mpeg_stream_facts(path)
    return None if facts is None else (facts.layer, facts.bitrate_kbps)


def _execute(service: AutomationService, path: Path, candidate: str) -> dict[str, Any]:
    preview = service.preview_review_apply(path, candidate)
    return service.execute_review_apply(
        path,
        candidate,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )


# ---- the setting -------------------------------------------------------------------------------


def test_the_setting_defaults_to_leave_out_and_travels_in_profiles() -> None:
    assert UserSettings().approved_layer_ii_handling == "leave_out"
    assert UserSettings(**CONVERT_FIRST).approved_layer_ii_handling == "convert_first"
    with pytest.raises(ValueError):
        UserSettings(approved_layer_ii_handling="rename")  # type: ignore[arg-type]
    assert {"approved_layer_ii_handling"} == V0863_LAYER_II_APPLY_PROFILE_FIELDS
    assert V0863_LAYER_II_APPLY_PROFILE_FIELDS <= V0863_PROFILE_FIELDS


# ---- convert first: single Apply, Bulk Apply, Undo together ------------------------------------


@needs_lame
def test_single_apply_converts_first_then_writes_and_undo_together_restores_the_mp2(
    tmp_path: Path,
) -> None:
    song = _song(tmp_path)
    original = song.read_bytes()
    service = _library_service(tmp_path, **CONVERT_FIRST)
    with closing(service):
        candidate = _candidate(service, song, "Synthetic Ballad (approved)")
        preview = service.preview_review_apply(song, candidate)
        assert preview["writable"] is True
        plan = preview["repairs"]
        assert plan["skipped"] is False
        (step,) = plan["steps"]
        assert step["kind"] == "mp2_conversion"
        assert step["tool"] == "MPEG Layer II conversion"
        assert step["undo_operation"] == "library.mp2_in_mp3.undo"
        assert step["text"].startswith(
            "Convert first (lossy): MPEG Layer II 160 kbps to MP3 320 kbps CBR"
        )
        assert (step["plan"]["source_kbps"], step["plan"]["target_kbps"]) == (160, 320)
        # The one confirmation binds the conversion with the tags.
        assert preview["confirmation_id"] != preview["manifest"]["manifest_id"]
        assert song.read_bytes() == original

        result = _execute(service, song, candidate)
        (conversion,) = result["repairs"]
        assert conversion["kind"] == "mp2_conversion"
        assert conversion["undo"]["operation"] == "library.mp2_in_mp3.undo"
        target = Path(result["target_path"])
        assert target.suffix == ".mp3"
        assert _layer(target) == (3, 320)
        assert inspect_media(target).metadata.title == "Synthetic Ballad (approved)"
        assert ID3(target).getall("APIC")[0].data == _cover()
        journal = service.invoke("library.mp2_in_mp3.journal", {})
        (entry,) = journal["entries"]
        assert entry["state"] == "CONVERTED"

        undone = service.invoke(
            "review.undo", {"operation_id": result["operation_id"], "with_repairs": True}
        )
        assert [item["kind"] for item in undone["repairs_undone"]] == ["mp2_conversion"]
        assert undone["repairs_undo_problems"] == []
        assert song.read_bytes() == original
        assert _layer(song) == (2, 160)


@needs_lame
def test_bulk_apply_converts_the_layer_ii_member_first_and_writes_the_batch(
    tmp_path: Path,
) -> None:
    song = _song(tmp_path)
    original = song.read_bytes()
    first = _aac_m4a(tmp_path / "Music" / "Synthetic Band - First Single.m4a")
    second = _aac_m4a(tmp_path / "Music" / "Synthetic Band - Second Single.m4a")
    service = _library_service(tmp_path, **CONVERT_FIRST)
    with closing(service):
        selections = [
            {"path": str(path), "candidate_id": _candidate(service, path, f"{name} (approved)")}
            for path, name in ((song, "Ballad"), (first, "First"), (second, "Second"))
        ]
        originals = {item["path"]: Path(item["path"]).read_bytes() for item in selections}
        preview = service.preview_bulk_review_apply(selections)
        assert preview["refused"] == []
        (planned,) = preview["repairs"]
        assert planned["path"] == str(song)
        assert [step["kind"] for step in planned["steps"]] == ["mp2_conversion"]
        result = service.execute_bulk_review_apply(
            selections,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        (conversion,) = result["repairs"]
        assert conversion["kind"] == "mp2_conversion"
        music = tmp_path / "Music"
        titles = {inspect_media(path).metadata.title for path in music.rglob("*.*")}
        assert {"Ballad (approved)", "First (approved)", "Second (approved)"} <= titles
        undone = service.undo_bulk_review_apply(str(result["operation_id"]), with_repairs=True)
        assert undone["repairs_found"] == 1 and undone["repairs_undo_problems"] == []
        assert song.read_bytes() == original
        assert {item["path"]: Path(item["path"]).read_bytes() for item in selections} == originals


@needs_lame
def test_a_conversion_that_fails_leaves_the_file_as_it_was_and_never_renames_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _song(tmp_path)
    original = song.read_bytes()
    service = _library_service(tmp_path, **CONVERT_FIRST)
    with closing(service):
        candidate = _candidate(service, song, "Synthetic Ballad (approved)")
        preview = service.preview_review_apply(song, candidate)
        verify = mp2_conversion.verify_conversion

        def failing(*args: Any, **kwargs: Any) -> dict[str, Any]:
            checked = verify(*args, **kwargs)
            return {**checked, "verified": False, "checks": {"length": False}}

        monkeypatch.setattr(mp2_conversion, "verify_conversion", failing)
        with pytest.raises(WriteRefusedError, match="could not convert the file") as refused:
            service.execute_review_apply(
                song,
                candidate,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
        assert "nothing changed" in refused.value.refusal.message
        assert song.read_bytes() == original
        assert not song.with_suffix(".mp2").exists()
        assert inspect_media(song).metadata.title != "Synthetic Ballad (approved)"


# ---- the setting off, and convert not possible --------------------------------------------------


@needs_lame
def test_left_out_naming_the_conversion_while_the_setting_is_off(tmp_path: Path) -> None:
    song = _song(tmp_path)
    original = song.read_bytes()
    service = _library_service(tmp_path, approved_layer_ii_handling="leave_out")
    with closing(service):
        candidate = _candidate(service, song, "Synthetic Ballad (approved)")
        preview = service.preview_review_apply(song, candidate)
        assert preview["writable"] is False
        assert preview["repairs"] is None
        refusal = preview["write_refusal"]
        assert refusal["reason"] == "not_writable_codec_mismatch"
        assert "Convert it to a real MP3 first" in refusal["message"]
        assert refusal["next_step"]["operation"] == "library.mp2_in_mp3.preview"
        assert song.read_bytes() == original
        assert service.invoke("library.mp2_in_mp3.journal", {})["entries"] == []


@pytest.mark.parametrize(
    ("settings", "words"),
    [
        (
            {"mp2_in_mp3_container": "rename_to_mp2"},
            "MPEG Layer II under .mp3 is set to Rename to .mp2",
        ),
        ({"mp2_in_mp3_container": "report"}, "MPEG Layer II under .mp3 is set to Report only"),
        ({}, "ffmpeg with the MP3 encoder (libmp3lame) was not found"),
    ],
    ids=["rename", "report", "no-encoder"],
)
@needs_lame
def test_convert_first_leaves_the_file_out_with_the_reason_it_cannot_convert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    settings: dict[str, str],
    words: str,
) -> None:
    song = _song(tmp_path)
    original = song.read_bytes()
    if not settings:
        monkeypatch.setattr(mp2_conversion, "encoder_available", lambda _ffmpeg: False)
    other = _aac_m4a(tmp_path / "Music" / "Synthetic Band - First Single.m4a")
    third = _aac_m4a(tmp_path / "Music" / "Synthetic Band - Second Single.m4a")
    service = _library_service(tmp_path, **CONVERT_FIRST, **settings)
    with closing(service):
        candidate = _candidate(service, song, "Synthetic Ballad (approved)")
        preview = service.preview_review_apply(song, candidate)
        assert preview["writable"] is False
        refusal = preview["write_refusal"]
        assert refusal["reason"] == "not_writable_codec_mismatch"
        message = refusal["message"]
        assert "Its audio is not damaged" in message
        assert "is set to Convert it first, but" in message
        assert words in message
        assert "library.mp2_in_mp3.preview" in message
        assert not message.startswith("Damaged")
        assert refusal["next_step"]["operation"] == "library.mp2_in_mp3.preview"
        assert preview["repairs"]["skipped"] is True
        with pytest.raises(WriteRefusedError, match="Convert it first, but"):
            service.execute_review_apply(
                song, candidate, confirmation_id=str(preview["confirmation_id"])
            )
        # Bulk Apply leaves it out with the same words and writes the rest.
        selections = [
            {"path": str(song), "candidate_id": candidate},
            {"path": str(other), "candidate_id": _candidate(service, other, "First (approved)")},
            {"path": str(third), "candidate_id": _candidate(service, third, "Second (approved)")},
        ]
        bulk = service.preview_bulk_review_apply(selections)
        (left_out,) = bulk["refused"]
        assert left_out["path"] == str(song)
        assert left_out["reason"] == "not_writable_codec_mismatch"
        assert words in left_out["message"]
        assert song.read_bytes() == original
        assert not song.with_suffix(".mp2").exists()


# ---- Album mode ----------------------------------------------------------------------------------


def test_album_mode_holds_a_layer_ii_track_only_when_apply_would_leave_it_out() -> None:
    findings = json.dumps(
        [
            {
                "code": "extension_content_mismatch",
                "severity": "attention",
                "summary": "The file holds MPEG Layer II audio under a .mp3 name. BeatNeat "
                "can read its tags.",
            }
        ]
    )
    held = layer_ii_hold_reason(
        findings, layer_ii_mode="leave_out", container_mode="convert_to_mp3"
    )
    assert held is not None and "library.mp2_in_mp3.preview" in held
    assert "Convert it first" in held
    assert (
        layer_ii_hold_reason(
            findings, layer_ii_mode="convert_first", container_mode="convert_to_mp3"
        )
        is None
    )
    renamed = layer_ii_hold_reason(
        findings, layer_ii_mode="convert_first", container_mode="rename_to_mp2"
    )
    assert renamed is not None and "Rename to .mp2" in renamed
    aac = findings.replace("MPEG Layer II audio", "AAC (ADTS) audio")
    assert layer_ii_hold_reason(aac, layer_ii_mode="leave_out", container_mode="x") is None


@needs_lame
def test_album_apply_converts_the_layer_ii_track_first(tmp_path: Path) -> None:
    from beatneat.application.uat_seed import seed_synthetic_uat

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-album-layer-ii")
    service = AutomationService.open(seeded.app_paths)
    with closing(service):
        service.update_settings(
            {
                "review_album_mode": "on",
                "backup_directory": str(seeded.backup_directory),
                **CONVERT_FIRST,
            }
        )
        source = _song(tmp_path / "sources")
        # The Layer II track carries the seeded track's tags (the same album and artist).
        ID3(seeded.source_path).save(source)
        root = seeded.media_directory / "Album"
        first, second = root / "One.mp3", root / "Two.mp3"
        _add_track(service, source, first, number=1)
        _add_track(service, seeded.source_path, second, number=2)
        service.integrity_audit([first])
        mp2_original = first.read_bytes()

        def invoke(operation: str, **values: object) -> dict[str, Any]:
            return service.invoke(f"review.album.{operation}", {"path": str(first), **values})

        inspected = invoke("inspect")
        assert [item["state"] for item in inspected["tracks"]] == ["ready", "ready"], [
            (item["path"], item["reasons"]) for item in inspected["tracks"]
        ]
        approved = invoke("approve", review_id=inspected["review_id"])
        preview = invoke("apply.preview", review_id=approved["review_id"])
        (planned,) = preview["repairs"]
        assert planned["path"] == str(first)
        assert [step["kind"] for step in planned["steps"]] == ["mp2_conversion"]
        result = invoke(
            "apply.execute",
            review_id=approved["review_id"],
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        assert len(result["member_receipts"]) == 2
        assert _layer(first) == (3, 320)
        assert inspect_media(first).metadata.title == "Proposed One"
        assert first.read_bytes() != mp2_original

        # Under Leave it out, Album mode keeps a Layer II track out of the album, saying why.
        service.update_settings({"approved_layer_ii_handling": "leave_out"})
        other = seeded.media_directory / "Another Album"
        third, fourth = other / "Three.mp3", other / "Four.mp3"
        _add_track(service, source, third, number=3)
        _add_track(service, seeded.source_path, fourth, number=4)
        service.integrity_audit([third])
        inspected = service.invoke("review.album.inspect", {"path": str(fourth)})
        tracks = {item["path"]: item for item in inspected["tracks"]}
        assert tracks[str(third)]["state"] == "separate"
        assert "MPEG Layer II" in " ".join(tracks[str(third)]["reasons"])
        assert tracks[str(fourth)]["state"] == "ready"
