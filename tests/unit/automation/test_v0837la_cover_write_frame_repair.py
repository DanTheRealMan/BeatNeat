"""Cover writes verify final-frame trims and preserve an exact Undo.

Write a cover trims inside artwork staging, with one original backup. The internal Full Auto
cover flow uses its repair transaction. Synthetic MPEG frames and temporary folders only.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from tests.unit.application.test_v0711_truncated_frame_repair import (
    _FRAME,
    _ID3V1,
    _receipts,
    _service_with_truncated_source,
)

from beatneat.application.truncated_frame_repair import locate_truncated_final_frame
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import _artwork_plan_after_source_repair


def _service(tmp_path: Path, handling: str, backup_strategy: str = "full_file") -> Any:
    service, source = _service_with_truncated_source(tmp_path, handling, backup_strategy)
    service.update_settings({"embed_artwork": True})
    return service, source


def _photo(path: Path) -> Path:
    buffer = BytesIO()
    Image.new("RGB", (400, 400), "teal").save(buffer, format="PNG")
    path.write_bytes(buffer.getvalue())
    return path


@pytest.mark.parametrize("backup_strategy", ["full_file", "database_history"])
def test_a_cover_only_write_trims_the_frame_first(tmp_path: Path, backup_strategy: str) -> None:
    service, source = _service(tmp_path, "repair", backup_strategy)
    photo = _photo(tmp_path / "cover.png")
    original = source.read_bytes()
    try:
        preview = service.preview_cover_only(source, image_path=str(photo))
        assert preview["source_trim_paths"] == [str(source)]
        assert source.read_bytes() == original
        result = service.execute_cover_only(
            source, confirmation_id=str(preview["confirmation_id"]), synchronize_plex=False
        )

        (receipt,) = result["receipts"]
        assert result["source_repairs"] == [
            {
                "path": str(source),
                "kind": "truncated_final_frame",
                "operation_id": receipt["operation_id"],
            }
        ]
        data = source.read_bytes()
        # The partial frame is gone: 400 whole frames, then the ID3v1 trailer.
        assert _FRAME * 400 + b"TAG" in data
        assert locate_truncated_final_frame(data) is None
        assert read_media_embedded_front_cover(source) is not None
        assert Path(receipt["backup_path"]).read_bytes() == original
        assert _receipts(service, source) == ()  # the one artwork receipt covers both changes
        service.undo_artwork(receipt["operation_id"])
        assert source.read_bytes() == original
    finally:
        service.close()


def test_write_as_is_keeps_writing_the_cover_around_the_frame(tmp_path: Path) -> None:
    service, source = _service(tmp_path, "write_as_is")
    photo = _photo(tmp_path / "cover.png")
    try:
        preview = service.preview_cover_only(source, image_path=str(photo))
        result = service.execute_cover_only(
            source, confirmation_id=str(preview["confirmation_id"]), synchronize_plex=False
        )
        assert "source_repairs" not in result
        assert _receipts(service, source) == ()
        assert locate_truncated_final_frame(source.read_bytes()) is not None
    finally:
        service.close()


def test_a_trim_that_cannot_be_made_refuses_the_cover_write(tmp_path: Path) -> None:
    service, source = _service(tmp_path, "repair")
    photo = _photo(tmp_path / "cover.png")
    try:
        preview = service.preview_cover_only(source, image_path=str(photo))
        # The audit still reports the frame, but the trim is refused (no backup folder).
        service.update_settings({"backup_directory": None})
        before = source.read_bytes()
        with pytest.raises(ValueError, match="could not be trimmed"):
            service.execute_cover_only(
                source, confirmation_id=str(preview["confirmation_id"]), synchronize_plex=False
            )
        assert source.read_bytes() == before
        assert _receipts(service, source) == ()
    finally:
        service.close()


def test_a_failed_cover_stage_leaves_the_original_frame_and_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import artwork_mutation

    service, source = _service(tmp_path, "repair")
    original = source.read_bytes()
    photo = _photo(tmp_path / "cover.png")

    def write_failed(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("Artwork staging write refused")

    monkeypatch.setattr(artwork_mutation, "replace_artwork_in_staged_copy", write_failed)
    try:
        preview = service.preview_cover_only(source, image_path=str(photo))
        with pytest.raises(ValueError):
            service.execute_cover_only(
                source, confirmation_id=preview["confirmation_id"], synchronize_plex=False
            )
        assert source.read_bytes() == original
        assert _receipts(service, source) == ()
    finally:
        service.close()


def test_a_frame_trim_refuses_a_staged_copy_with_changed_audio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import artwork_mutation

    service, source = _service(tmp_path, "repair")
    original = source.read_bytes()
    photo = _photo(tmp_path / "cover.png")
    copy = artwork_mutation._copy_from_open_handle

    def changed_copy(path: Path, descriptor: int, destination: Path) -> None:
        copy(path, descriptor, destination)
        if destination.parent == source.parent:
            data = bytearray(destination.read_bytes())
            data[12] ^= 1
            destination.write_bytes(data)

    monkeypatch.setattr(artwork_mutation, "_copy_from_open_handle", changed_copy)
    try:
        preview = service.preview_cover_only(source, image_path=str(photo))
        with pytest.raises(ValueError, match="staged copy has changed"):
            service.execute_cover_only(
                source, confirmation_id=preview["confirmation_id"], synchronize_plex=False
            )
        assert source.read_bytes() == original
    finally:
        service.close()


def test_a_repair_rebinds_only_its_own_file_of_a_plan(tmp_path: Path) -> None:
    from beatneat.application.truncated_frame_repair import repair_truncated_final_frame
    from beatneat.automation.service import capture_source_identity

    @dataclass(frozen=True)
    class Plan:  # the one field the rebinding reads and replaces
        source_identities: tuple[Any, ...]

    first, second = tmp_path / "a.mp3", tmp_path / "b.mp3"
    for path in (first, second):
        path.write_bytes(_FRAME * 50 + _FRAME[:100] + _ID3V1)
    plan = Plan((capture_source_identity(first), capture_source_identity(second)))
    repair = repair_truncated_final_frame(second, backup_root=tmp_path / "b", operation_id="op")

    rebound = _artwork_plan_after_source_repair(plan, repair)  # type: ignore[arg-type]

    assert rebound.source_identities[0] == plan.source_identities[0]
    assert rebound.source_identities[1] == capture_source_identity(second)
    with pytest.raises(ValueError, match="changed after its cover was confirmed"):
        _artwork_plan_after_source_repair(rebound, repair)


# --- a held track's reviewed cover (Full Auto, 0.7.65 C8) -------------------------------------


def _held_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repairs: Any) -> tuple[Any, Any]:
    from tests.unit.automation.test_v0764_reviewed_cover_kept_album import (
        _CAA_URL,
        _Artwork,
        _image,
        _use_artwork,
    )
    from tests.unit.automation.test_v0765_held_track_covers import _CHOICE, _hold, _run

    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.automation.service import AutomationService

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0837la-held")
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    service = AutomationService.open(seeded.app_paths)
    try:
        _hold(service, monkeypatch, "manual_release_review")
        monkeypatch.setattr(service, "_full_auto_repair_truncated_frame_before_write", repairs)
        return seeded, _run(service, seeded, monkeypatch, dict(_CHOICE))["item"]
    finally:
        service.close()


def test_a_held_tracks_cover_write_runs_the_repair_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repaired: list[Path] = []
    seeded, item = _held_run(tmp_path, monkeypatch, lambda source: repaired.append(Path(source)))
    assert item["artwork_embedded_on_hold"] is True
    assert repaired == [Path(seeded.source_path)]


def test_a_failed_trim_leaves_a_held_track_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.service import _FullAutoExpectedOutcome

    def refuse(_source: Path) -> None:
        raise _FullAutoExpectedOutcome(
            outcome="source_recovery_required",
            requires_attention=True,
            message="The truncated final MPEG frame could not be trimmed before writing.",
        )

    _seeded, item = _held_run(tmp_path, monkeypatch, refuse)
    assert not item.get("artwork_embedded_on_hold")
    assert item["artwork_on_hold_exclusion"] == "source_recovery_required"
    assert any("could not be trimmed" in text for text in item["warnings"])
