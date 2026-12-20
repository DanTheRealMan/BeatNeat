"""v0.7.27: the API repairs a hidden ".38 Special - ..." file and never writes another hidden name.

Example: five files were renamed ".38 Special - Hold On Loosely.mp3" (four) and ".38 Special -
Rockin' Into the Night.mp3" (one), hidden on the NAS and from Plex. ``library.rename.preview`` /
``library.rename.execute`` now propose their visible spelling "<U+2024>38 Special - ...", and the
repaired name is stable on the next pass. Tag Apply never keeps a hidden name either: a locked or
Keep Current filename, Keep Current paths and a collision's current-path fallback keep the file's
visible spelling. Everything runs on the synthetic UAT seed.
"""

from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from sqlalchemy import select

from beatneat.application.metadata_mutation import build_collision_safe_mutation_manifest
from beatneat.application.mutation_plan import SourceIdentity, build_mutation_manifest
from beatneat.application.plex_integration import (
    PlexLocalFileProbe,
    PlexTrack,
    plex_track_is_same_file,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository

DOT = "\N{ONE DOT LEADER}"
HIDDEN = ".38 Special - Hold On Loosely.mp3"
VISIBLE = f"{DOT}38 Special - Hold On Loosely.mp3"


def _hidden_track(tmp_path: Path, name: str) -> tuple[Any, AutomationService, Path]:
    """The seed's track tagged .38 Special "Hold On Loosely" and renamed to the hidden name."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    tags = ID3(seeded.source_path)
    tags.setall("TIT2", [TIT2(encoding=3, text=["Hold On Loosely"])])
    tags.setall("TPE1", [TPE1(encoding=3, text=[".38 Special"])])
    tags.save(seeded.source_path)
    hidden = seeded.source_path.with_name(HIDDEN)
    os.replace(seeded.source_path, hidden)
    stat = hidden.stat()
    with service.session_factory.begin() as session:
        InventoryRepository(session).relocate_filename_only(
            source_path=seeded.source_path,
            target_path=hidden,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
        )
        record = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert record is not None and candidate is not None
        record.title, record.artist = "Hold On Loosely", ".38 Special"
        candidate.title, candidate.artist = "Hold On Loosely", ".38 Special"
    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
    )
    return seeded, service, hidden


def test_library_rename_repairs_a_hidden_file_and_the_repair_is_stable(tmp_path: Path) -> None:
    _seeded, service, hidden = _hidden_track(tmp_path, "rename")
    before = hidden.read_bytes()
    try:
        preview = service.invoke("library.rename.preview", {"paths": [str(hidden)]})
        assert preview["renamed_count"] == 1
        assert preview["changes"] == [
            {"source": str(hidden), "target": str(hidden.with_name(VISIBLE))}
        ]
        receipt = service.invoke(
            "library.rename.execute",
            {"paths": [str(hidden)], "confirmation_id": preview["confirmation_id"]},
        )
        visible = hidden.with_name(VISIBLE)
        assert receipt["renamed_count"] == 1
        assert not hidden.exists()
        assert visible.read_bytes() == before
        # The repaired file is stable: the next preview has nothing to change.
        again = service.invoke("library.rename.preview", {"paths": [str(visible)]})
        assert again["renamed_count"] == 0
        assert again["unchanged_count"] == 1
        inventory = service.get_inventory(visible)
        assert Path(str(inventory["path"])).name == VISIBLE
    finally:
        service.close()


@pytest.mark.parametrize(
    ("options", "settings"),
    [
        ({"lock_filename": True}, {}),
        ({}, {"path_update_mode": "keep_current"}),
    ],
    ids=["locked_filename", "keep_current_paths"],
)
def test_tag_apply_never_keeps_a_hidden_filename(
    tmp_path: Path, options: dict[str, bool], settings: dict[str, object]
) -> None:
    seeded, service, hidden = _hidden_track(tmp_path, "apply-" + "-".join(options or settings))
    try:
        if settings:
            service.update_settings(settings)
        service.approve(hidden, seeded.candidate_id, lock_title=True, lock_artist=True)
        preview = service.preview_review_apply(hidden, seeded.candidate_id, **options)
        manifest = preview["manifest"]
        assert Path(str(manifest["target_path"])).name == VISIBLE
        assert Path(str(manifest["target_path"])).parent == hidden.parent
        assert preview["path_change_kind"] == "rename"
    finally:
        service.close()


def _identity(path: Path) -> SourceIdentity:
    return SourceIdentity(path=path, size_bytes=1, modified_time_ns=1, sha256_hex="0" * 64)


def _values() -> ManagedID3Values:
    return ManagedID3Values(
        title="Hold On Loosely",
        artist=".38 Special",
        album_artist=".38 Special",
        album="Wild-Eyed Southern Boys",
        track_number=3,
        track_total=9,
        disc_number=1,
        disc_total=1,
        date="1981",
        genre="Rock",
    )


def test_a_collision_fallback_keeps_the_visible_spelling(tmp_path: Path) -> None:
    root = tmp_path / "library"
    folder = root / "Night Magic - Rock"
    folder.mkdir(parents=True)
    source = folder / HIDDEN
    source.write_bytes(b"hidden")
    occupied = folder / "Taken.mp3"
    occupied.write_bytes(b"other")
    values = _values()

    safe = build_collision_safe_mutation_manifest(
        decision_id="decision",
        source=_identity(source),
        managed_values=values,
        library_root=root,
        target_relative_path=PureWindowsPath("Night Magic - Rock/Taken.mp3"),
        backup_root=tmp_path / "backups",
        intake_folders=(),
    )

    assert safe.skipped_occupied_destination == occupied
    assert safe.manifest.target_path == folder / VISIBLE
    # Both the standardized destination and the visible spelling are taken: refused clearly.
    (folder / VISIBLE).write_bytes(b"visible")
    with pytest.raises(ValueError, match="both occupied"):
        build_collision_safe_mutation_manifest(
            decision_id="decision",
            source=_identity(source),
            managed_values=values,
            library_root=root,
            target_relative_path=PureWindowsPath("Night Magic - Rock/Taken.mp3"),
            backup_root=tmp_path / "backups",
            intake_folders=(),
        )


def test_no_manifest_targets_a_hidden_file_name(tmp_path: Path) -> None:
    root = tmp_path / "library"
    root.mkdir()
    source = root / "Hold On Loosely.mp3"

    def build(relative: str) -> object:
        return build_mutation_manifest(
            decision_id="decision",
            source=_identity(source),
            managed_values=_values(),
            library_root=root,
            target_relative_path=PureWindowsPath(relative),
            backup_root=tmp_path / "backups",
        )

    with pytest.raises(ValueError, match="safe Windows path"):
        build(HIDDEN)
    with pytest.raises(ValueError, match="safe Windows path"):
        build(f"Folder/{HIDDEN}")
    # A kept current folder is not rendered, so a hidden folder may stay; the file is visible.
    assert build(f".kept folder/{VISIBLE}").target_path.name == VISIBLE  # type: ignore[attr-defined]
    assert build(VISIBLE).target_path.name == VISIBLE  # type: ignore[attr-defined]


def test_plex_matches_the_repaired_path_exactly(tmp_path: Path) -> None:
    """Plex never listed the hidden name; the visible one is a new exact path."""

    folder = tmp_path / "library" / "Night Magic - Rock"
    folder.mkdir(parents=True)
    (folder / VISIBLE).write_bytes(b"visible")
    root = tmp_path / "library"

    def to_local(plex_path: str) -> Path | None:
        parts = PureWindowsPath(plex_path.replace("/", "\\")).parts
        if parts[:2] != ("\\", "music"):
            return None
        return root.joinpath(*parts[2:])

    expected = f"/music/Night Magic - Rock/{VISIBLE}"
    track = PlexTrack(
        rating_key="1",
        file_path=expected,
        title="Hold On Loosely",
        artist=".38 Special",
        album="Night Magic",
        date=None,
        has_artwork=False,
    )
    probe = PlexLocalFileProbe(to_local)

    assert plex_track_is_same_file(expected, track, probe.is_distinct_file)
    # Before the repair the file was hidden; a Plex item of another existing visible file of
    # the same folded spelling is never bound to it.
    (folder / HIDDEN).write_bytes(b"hidden")
    assert not plex_track_is_same_file(
        f"/music/Night Magic - Rock/{HIDDEN}", track, probe.is_distinct_file
    )
