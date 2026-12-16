"""The automatic Plex checkpoint can reopen pending scope but cannot supply write authority."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_followup_repository import (
    PlexFollowUpCheckpoint,
    PlexFollowUpRepository,
    PlexFollowUpScope,
)


def test_followup_checkpoints_belong_to_one_configured_library(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    old = tmp_path / "first.mp3"
    new = tmp_path / "second.mp3"
    scope = PlexFollowUpScope(
        paths=(new,), former_paths=(old,), discovery=(new,), scan_required=True, watermark="17"
    )
    pending = PlexFollowUpCheckpoint(pending=(scope,), paused=scope)
    writer = PlexFollowUpRepository(factory)
    writer.save("a" * 64, pending)

    reader = PlexFollowUpRepository(factory)
    assert reader.load("b" * 64) is None
    assert reader.load("a" * 64) == pending

    writer.save("a" * 64, PlexFollowUpCheckpoint())
    assert reader.load("a" * 64) is None


@pytest.mark.parametrize(
    "value",
    (
        '{"paths":["relative.mp3"],"scan_required":true}',
        '{"paths":["M:/Music/file.mp3"],"scan_required":true,"confirmation_id":"invented"}',
        '{"paths":["M:/Music/file.mp3"],"scan_required":"yes"}',
    ),
)
def test_persisted_scope_refuses_invalid_path_or_authority(value: str) -> None:
    with pytest.raises(ValidationError):
        PlexFollowUpScope.model_validate_json(value, strict=True)
