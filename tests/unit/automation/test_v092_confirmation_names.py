"""Keep every changed recording's explanation with the song that earned it."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.automation.test_v092_review_recording import (
    _OTHER,
    _PRINT,
    Approval,
    _batch,
    _row,
    _touch,
)
from tests.unit.automation.test_v092_review_recording import approved as approved

from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.review_recording import recheck_confirmed_recordings
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintAvailability,
    FingerprintResult,
)
from beatneat.db.models import InventoryRecordModel


def _selection(approved: Approval, monkeypatch: pytest.MonkeyPatch, different: int):
    _, service = approved
    batch = _batch(approved)
    paths = [Path(row["path"]) for row in batch]
    ids = [_row(service, path).id for path in paths]
    with service.session_factory.begin() as session:
        for record_id in ids:
            record = session.get(InventoryRecordModel, record_id)
            assert record is not None
            record.fingerprint_state = "ready"
            record.fingerprint = _PRINT
            record.fingerprint_duration_seconds = 52.0

    def sound(_adapter: ChromaprintAdapter, path: Path) -> FingerprintResult:
        return FingerprintResult(_OTHER if path == paths[different] else _PRINT, 52.0)

    ready = FingerprintAvailability(available=True, executable="fpcalc", reason="")
    monkeypatch.setattr(ChromaprintAdapter, "availability", lambda _adapter: ready)
    monkeypatch.setattr(ChromaprintAdapter, "fingerprint", sound)
    return batch, paths


@pytest.mark.parametrize("different", [0, 1, 2])
@pytest.mark.parametrize("desktop", [True, False], ids=["desktop", "server"])
def test_only_one_of_three_changed_songs_has_different_audio(
    approved: Approval, monkeypatch: pytest.MonkeyPatch, different: int, desktop: bool
) -> None:
    _, service = approved
    batch, paths = _selection(approved, monkeypatch, different)
    preview = service.preview_bulk_review_apply(batch)
    plan = service._build_bulk_plan(batch)[0]
    manifests = tuple(member.manifest for member in plan.members)
    for path in paths:
        _touch(path)
    originals = [path.read_bytes() for path in paths]

    with pytest.raises(MetadataMutationError if desktop else ValueError) as refused:
        if desktop:
            recheck_confirmed_recordings(service.session_factory, service._settings(), manifests)
        else:
            service.execute_bulk_review_apply(batch, confirmation_id=preview["confirmation_id"])

    message = str(refused.value)
    assert f"{paths[different].name}: This file holds a different recording" in message
    assert message.count("This file holds a different recording") == 1
    assert str(paths[0].parent) not in message
    if desktop:
        assert f"{paths[0].name} and 2 more" in message
    assert [path.read_bytes() for path in paths] == originals


@pytest.mark.parametrize("also_changed", [False, True])
def test_missing_song_does_not_hide_a_later_change(
    approved: Approval, monkeypatch: pytest.MonkeyPatch, also_changed: bool
) -> None:
    _, service = approved
    batch, paths = _selection(approved, monkeypatch, 2)
    plan = service._build_bulk_plan(batch)[0]
    manifests = tuple(member.manifest for member in plan.members)
    paths[0].unlink()
    if also_changed:
        _touch(paths[2])
    with pytest.raises(MetadataMutationError) as refused:
        recheck_confirmed_recordings(service.session_factory, service._settings(), manifests)
    message = str(refused.value)
    assert f"{paths[0].name} is missing" in message
    assert paths[1].name not in message and str(paths[0].parent) not in message
    assert (f"{paths[2].name}: This file holds a different recording" in message) == also_changed
    assert not paths[0].exists()


def test_full_auto_names_the_files_that_no_longer_match(
    approved: Approval, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, service = approved
    _, paths = _selection(approved, monkeypatch, 2)
    service.update_settings(
        {"embed_artwork": True, "online_lookup_enabled": True, "full_auto_processing_enabled": True}
    )
    plan = service.preview_full_auto(paths)
    for path in paths[1:]:
        _touch(path)
    originals = [path.read_bytes() for path in paths]
    result = service.execute_full_auto(paths, confirmation_id=plan["confirmation_id"])
    refused = [item for item in result["items"] if item["outcome"] == "source_changed"]
    assert {item["path"] for item in refused} == set(map(str, paths[1:]))
    assert all(not item["applied"] and not item["artwork_embedded"] for item in refused)
    assert all(str(paths[0].parent) not in item["message"] for item in refused)
    assert [path.read_bytes() for path in paths[1:]] == originals[1:]


def test_unknown_confirmation_does_not_claim_the_selection_changed(
    approved: Approval, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, service = approved
    _, paths = _selection(approved, monkeypatch, 1)
    service.update_settings(
        {"embed_artwork": True, "online_lookup_enabled": True, "full_auto_processing_enabled": True}
    )
    with pytest.raises(ValueError, match="current exact batch") as refused:
        service.execute_full_auto(paths, confirmation_id="not-from-this-process")
    assert f"Current selection: {paths[0].name} and 2 more." in str(refused.value)
    assert "changed since" not in str(refused.value)
