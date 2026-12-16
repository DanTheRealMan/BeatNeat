"""0.7.93 (F5 of the group-processing analysis): the tranche's Plex re-sync honours each row's field
limits.

``_step_plex`` re-synchronized the files that differ in Plex with ``fields=None``, ignoring the
per-row limits Full Auto's own Plex sync keeps: a preserved release publishes only its title and
artist (and the date it wrote when dated from its original release), a held row's cover-only
write only its cover. Now each row passes its allowed fields, and the re-sync engine groups paths
by identical field sets. Synthetic tranche rows and a recording fake of ``plex.sync``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.plex_check_operations import PlexCheckOperations
from beatneat.automation.service import AutomationService
from beatneat.automation.tranche_operations import (
    TrancheOperations,
    _Context,
    plex_field_scope,
)
from beatneat.config import UserSettings
from beatneat.db.tranche_repository import TrancheJobRepository

pytestmark = pytest.mark.allow_loopback


def _item(**full_auto: Any) -> Any:
    return SimpleNamespace(detail={"full_auto": full_auto})


def test_each_rows_scope() -> None:
    assert plex_field_scope(_item(release_preserved=True)) == ["artist", "title"]
    assert plex_field_scope(
        _item(release_preserved=True, date_reason="same album dated from its original release")
    ) == ["artist", "date", "title"]
    assert plex_field_scope(_item(artwork_embedded_on_hold=True)) == ["artwork"]
    assert plex_field_scope(_item(applied=True)) is None


class _Sync:
    """``plex.sync``'s preview and execute, recording each batch's paths and allowed fields."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], set[str] | None]] = []

    def _settings(self) -> UserSettings:
        return UserSettings()

    def preview_plex_sync(self, paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        return {"confirmation_id": "c" * 32}

    def execute_plex_sync(
        self, paths: list[Path], *, allowed_fields: set[str] | None, **_kwargs: Any
    ) -> dict[str, Any]:
        self.calls.append(([str(path) for path in paths], allowed_fields))
        return {"status": "completed", "metadata_update_count": len(paths)}


def test_the_engine_groups_paths_by_their_fields(tmp_path: Path) -> None:
    sync = _Sync()
    engine = PlexCheckOperations(sync)  # type: ignore[arg-type]
    preserved = str(tmp_path / "A" / "preserved.mp3")
    held = str(tmp_path / "B" / "held.mp3")
    normal = str(tmp_path / "C" / "normal.mp3")

    result = engine.resync_paths(
        [preserved, held, normal],
        fields=None,
        batch_size=100,
        pause_seconds=0,
        verify=False,
        field_scopes={preserved: ["title", "artist"], held: ["artwork"]},
    )

    by_path = {paths[0]: allowed for paths, allowed in sync.calls}
    assert by_path[preserved] == {"artist", "title"}
    assert by_path[held] == {"artwork"}
    assert by_path[normal] is None  # a normal row re-syncs everything
    assert result["status"] == "completed"
    assert result["synchronized_paths_count"] == 3
    assert {tuple(scope["fields"] or ()) for scope in result["field_scopes"]} == {
        ("artist", "title"),
        ("artwork",),
        (),
    }


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0793-resync-scopes")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def test_the_tranche_plex_step_passes_each_rows_fields(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    paths = []
    for name in ("preserved", "held", "normal"):
        path = tmp_path / name / f"{name}.mp3"
        path.parent.mkdir()
        path.write_bytes(b"x")
        paths.append(str(path))
    details = [
        {"release_preserved": True},
        {"artwork_embedded_on_hold": True},
        {"applied": True},
    ]
    tranche_id = uuid.uuid4().hex
    with service.session_factory.begin() as session:
        repository = TrancheJobRepository(session)
        repository.insert(
            tranche_id=tranche_id,
            name="scopes",
            document_sha256="1" * 64,
            settings={},
            steps={"plex": {"status": "pending"}},
            items=[
                {"index": index, "path": path, "current_path": path, "decision": "automatic"}
                for index, path in enumerate(paths)
            ],
        )
        for index, full_auto in enumerate(details):
            repository.update_item(
                tranche_id, index, state="written", detail={"full_auto": full_auto}
            )
    settings = service._settings().model_copy(
        update={"plex_enabled": True, "plex_sync_mode": "automatic"}
    )
    monkeypatch.setattr(service, "_settings", lambda: settings)
    monkeypatch.setattr(
        service,
        "plex_check",
        lambda chunk, **_kwargs: {
            "items": [{"requested_path": str(path), "status": "different"} for path in chunk]
        },
    )
    seen: dict[str, Any] = {}

    def resync(self: Any, resync_paths: list[str], **kwargs: Any) -> dict[str, Any]:
        seen.update(paths=list(resync_paths), **kwargs)
        return {"status": "completed", "verification": {"remaining_paths": []}}

    monkeypatch.setattr(PlexCheckOperations, "resync_paths", resync)
    context = _Context(
        tranche_id=tranche_id,
        settings={},
        continue_after_gate=False,
        stop_after_pilot=False,
        progress=None,
        is_cancelled=None,
    )

    summary = TrancheOperations(service)._step_plex(context)

    assert summary["status"] == "checked" and summary["resynchronized"] == 3
    scopes = {Path(path).stem: fields for path, fields in seen["field_scopes"].items()}
    assert scopes == {"preserved": ["artist", "title"], "held": ["artwork"]}
    assert seen["fields"] is None
