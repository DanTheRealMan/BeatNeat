"""0.8.15: cover facts kept current through writes (``cover_facts_at_write``).

A write that changes a Library file leaves its cover facts marked stale (migration 0084: kept,
``stale_at`` set, never silently current); the refresher reads them again after the write; moves
and renames that leave the bytes alone keep them current; a superseded projection carries them;
every reader of ``cover_facts`` ignores a stale row (or counts it apart where that is the point);
records whose inspection failed stay out of the cover facts' scope; the setting, its profile
version and its interfaces. Synthetic library in temporary folders only.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.cover_facts_support import picture, set_cover, track

from beatneat.application import album_index
from beatneat.application import settings_profile as _settings_profile
from beatneat.application.cover_facts import (
    cover_facts_coverage,
    current_pictures,
    summarize_album_covers,
)
from beatneat.application.library_albums import list_albums
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V08XAC_PROFILE_FIELDS,
    V08XC_PROFILE_FIELDS,
    V08XD_PROFILE_FIELDS,
    V08XF_PROFILE_FIELDS,
    V08XH_PROFILE_FIELDS,
    V08XK_PROFILE_FIELDS,
    V08XL_PROFILE_FIELDS,
    V08XP2_PROFILE_FIELDS,
    V08XP_PROFILE_FIELDS,
    V08XRC_PROFILE_FIELDS,
    V08XT_PROFILE_FIELDS,
    V08XY_PROFILE_FIELDS,
    V08XZ_PROFILE_FIELDS,
    V0836DQ_PROFILE_FIELDS,
    V0836LM_PROFILE_FIELDS,
    V0837_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.application.tool_states import read_tool_states
from beatneat.automation.cover_facts_at_write import CoverFactsRefresher, stale_targets
from beatneat.automation.cover_facts_runs import select_targets, summary_document
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.cover_facts_repository import CoverFactsStore
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.domain.cover_facts import CoverFacts


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    """Album A: 01 (a small 100 px picture) and 02 (400 px, another picture): mixed and small.
    Album B: one track with a 400 px cover. A scan records every file's facts."""

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    track(music / "A" / "01.mp3", title="One", cover=picture(100, seed=2))
    track(music / "A" / "02.mp3", title="Two", cover=picture(400, seed=1))
    track(music / "B" / "01.mp3", title="Solo", album="Other", cover=picture(400, seed=3))
    service.add_root(music)
    service.scan(roots=[music])
    album_index.clear_album_caches()
    try:
        yield service, music
    finally:
        service.close()
        album_index.clear_album_caches()


def _record_id(service: AutomationService, path: Path) -> int:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return int(record.id)


def _facts_rows(service: AutomationService) -> dict[int, tuple[int | None, bool]]:
    """Record id -> (stored width, stale)."""

    with service.session_factory() as session:
        return {
            int(record): (width, bool(stale))
            for record, width, stale in session.execute(
                text("SELECT inventory_record_id, width, stale_at IS NOT NULL FROM cover_facts")
            )
        }


def _project_write(service: AutomationService, path: Path, *, kind: str = "file") -> None:
    """The inventory's projection of a committed write of ``path`` (its new size and time)."""

    info = os.stat(path)
    with service.session_factory.begin() as session:
        inventory = InventoryRepository(session)
        if kind == "artwork":
            inventory.project_artwork_source_identity(
                path=path, size_bytes=info.st_size, modified_time_ns=info.st_mtime_ns, status="ok"
            )
        else:
            inventory.project_committed_file(
                source_path=path,
                target_path=path,
                size_bytes=info.st_size,
                modified_time_ns=info.st_mtime_ns,
                status="ok",
            )


def _write(service: AutomationService, path: Path, cover: bytes, *, kind: str = "file") -> None:
    set_cover(path, cover)
    _project_write(service, path, kind=kind)


# -- the trigger keeps a written file's facts, stale ------------------------------------------


@pytest.mark.parametrize(
    "kind",
    [
        # Review apply, Full Auto, batch writes, the tools' writes and their Undo: the file
        # transaction's projection (FileProjectionService -> project_committed_file).
        "file",
        # Cover writes (Write a cover, cover-only retries, Full Auto's covers) and their Undo.
        "artwork",
        # Conversions and repairs that project through a scan of the written file (MP2 in MP3,
        # RIFF-wrapped MP3), and any change a scan finds.
        "scan",
    ],
)
def test_each_write_family_leaves_stale_facts_that_the_refresher_reads(
    library: tuple[AutomationService, Path], kind: str
) -> None:
    service, music = library
    written = music / "A" / "01.mp3"
    record = _record_id(service, written)
    assert _facts_rows(service)[record] == (100, False)

    service.update_settings({"cover_facts_at_scan": "off"})
    if kind == "scan":
        set_cover(written, picture(800, seed=2))
        service.scan(selected_files=[written])
    else:
        _write(service, written, picture(800, seed=2), kind=kind)
    # Kept, marked stale, never current for the readers.
    assert _facts_rows(service)[record] == (100, True)
    assert cover_facts_coverage(service.session_factory).tracks_stale == 1
    assert [target.record_id for target in stale_targets(service.session_factory)] == [record]

    result = service.cover_facts_refresher.run_once()

    assert result["stored"] == 1
    assert _facts_rows(service)[record] == (800, False)
    assert cover_facts_coverage(service.session_factory).tracks_stale == 0
    assert service.cover_facts_refresher.run_once()["selected"] == 0


def test_the_service_reads_them_after_a_write_operation_ends(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    written = music / "B" / "01.mp3"
    record = _record_id(service, written)
    # A write operation as a transport runs it (the activity registry), its projection inside.
    with service.activity.track("library.rename.execute", transport="http"):
        _write(service, written, picture(640, seed=3))
        assert _facts_rows(service)[record] == (400, True)
    assert service.cover_facts_refresher.wait_idle(30)
    assert _facts_rows(service)[record] == (640, False)
    # A read-only operation asks for nothing.
    passes = service.cover_facts_refresher.passes
    with service.activity.track("library.duplicates.audit", transport="http"):
        pass
    assert service.cover_facts_refresher.wait_idle(5)
    assert service.cover_facts_refresher.passes == passes


def test_skip_and_a_read_only_process_leave_them_stale(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    written = music / "A" / "02.mp3"
    record = _record_id(service, written)
    _write(service, written, picture(500, seed=1))

    service.update_settings({"cover_facts_at_write": "skip"})
    assert service.cover_facts_refresher.run_once() == {"status": "skipped", "reason": "setting"}
    service.update_settings({"cover_facts_at_write": "record"})

    class _ReadOnly:
        writes_accepted = False

    service.writer_readiness = _ReadOnly()
    try:
        assert service.cover_facts_refresher.run_once()["reason"] == "read_only"
    finally:
        service.writer_readiness = None
    assert _facts_rows(service)[record] == (400, True)
    # Read cover facts selects them, as it selects the never-read ones.
    selection = select_targets(service.session_factory)
    assert [target.record_id for target in selection.targets] == [record]


def test_a_file_whose_read_failed_waits_until_it_changes_again(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    written = music / "A" / "01.mp3"
    record = _record_id(service, written)
    _write(service, written, picture(300, seed=4))
    reads: list[str] = []

    def unreadable(path: str) -> CoverFacts:
        reads.append(path)
        raise OSError("the volume does not answer")

    refresher = CoverFactsRefresher(
        lambda: service.session_factory,
        settings=lambda: UserSettings(),
        writes_running=lambda: False,
        may_write=lambda: True,
        reader=unreadable,
    )
    assert refresher.run_once()["by_outcome"] == {"unavailable": 1}
    assert refresher.run_once()["selected"] == 0  # the same identity is not tried again
    assert len(reads) == 1
    _write(service, written, picture(320, seed=4))
    assert refresher.run_once()["selected"] == 1
    assert _facts_rows(service)[record][1] is True


# -- moves and renames ----------------------------------------------------------------------


def test_a_rename_or_move_that_keeps_the_bytes_keeps_the_facts_current(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    source = music / "A" / "02.mp3"
    record = _record_id(service, source)
    target = music / "A" / "02 Two.mp3"
    os.replace(source, target)  # a rename keeps the size and modification time
    info = os.stat(target)
    with service.session_factory.begin() as session:
        moved = InventoryRepository(session).relocate_filename_only(
            source_path=source,
            target_path=target,
            size_bytes=info.st_size,
            modified_time_ns=info.st_mtime_ns,
        )
    assert int(moved.id) == record
    assert _facts_rows(service)[record] == (400, False)
    # The Apply's move of unchanged bytes into another folder keeps them too.
    folder = music / "C" / "02 Two.mp3"
    folder.parent.mkdir()
    os.replace(target, folder)
    with service.session_factory.begin() as session:
        InventoryRepository(session).relocate_discovered_file(
            source_path=target,
            target_path=folder,
            size_bytes=info.st_size,
            modified_time_ns=info.st_mtime_ns,
            status="ok",
        )
    assert _facts_rows(service)[record] == (400, False)
    assert service.cover_facts_refresher.run_once()["selected"] == 0


def test_a_superseded_projection_carries_the_facts_to_the_promoted_record(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    source = music / "A" / "01.mp3"
    source_record = _record_id(service, source)
    # The write's target, already seen by a rescan before the projection (no facts of its own).
    target = music / "A" / "01 One.mp3"
    shutil.copy2(source, target)
    set_cover(target, picture(700, seed=2))
    service.update_settings({"cover_facts_at_scan": "off"})
    service.scan(selected_files=[target])
    observed = _record_id(service, target)
    assert observed not in _facts_rows(service)
    info = os.stat(target)
    with service.session_factory.begin() as session:
        InventoryRepository(session).project_committed_file(
            source_path=source,
            target_path=target,
            size_bytes=info.st_size,
            modified_time_ns=info.st_mtime_ns,
            status="ok",
        )
    rows = _facts_rows(service)
    assert source_record not in rows
    assert rows[observed] == (100, True)  # carried, stale: the written file is another picture
    service.cover_facts_refresher.run_once()
    assert _facts_rows(service)[observed] == (700, False)


# -- every reader ignores a stale row -------------------------------------------------------


def test_every_reader_ignores_a_stale_row_or_counts_it_apart(
    library: tuple[AutomationService, Path],
) -> None:
    """Album A was mixed and small through 01's 100 px picture. 01 is written with 02's picture:
    its stored facts (100 px, another picture) are stale now, so no reader may still call the
    album mixed or small; the counts say one track changed since its facts were read."""

    service, music = library
    written = music / "A" / "01.mp3"
    record = _record_id(service, written)
    two = _record_id(service, music / "A" / "02.mp3")
    album_index.clear_album_caches()
    before = list_albums(service.session_factory, album_filter="mixed_covers")
    assert before["total"] == 1
    _write(service, written, picture(400, seed=1))
    factory = service.session_factory
    assert _facts_rows(service)[record] == (100, True)

    # The summary and the pictures behind it.
    assert record not in current_pictures(factory, {record, two})
    summaries = summarize_album_covers(factory, {"a": (record, two)})
    assert summaries["a"].tracks_with_facts == 1 and not summaries["a"].mixed
    assert summaries["a"].short_side == 400
    # Coverage and status.
    coverage = cover_facts_coverage(factory)
    assert (coverage.tracks_with_facts, coverage.tracks_in_scope, coverage.tracks_stale) == (
        2,
        3,
        1,
    )
    status = service.invoke("library.cover_facts.status")
    assert status["coverage"]["tracks_changed_since_read"] == 1
    assert status["coverage"]["tracks_never_read"] == 0
    assert status["rows"]["stale"] == 1 and status["rows"]["rows"] == 2
    # The Albums list, its filters, badges and coverage (and the desktop's read).
    for album_filter in ("mixed_covers", "small_cover"):
        assert list_albums(factory, album_filter=album_filter)["total"] == 0
    listed = list_albums(factory)
    assert listed["cover_facts"]["tracks_with_facts"] == 2
    assert not any("mixed_covers" in item["cover_states"] for item in listed["albums"])
    index = album_index.read_album_index(factory)
    facts = album_index.read_album_facts(factory, index)
    assert facts.coverage.tracks_stale == 1
    assert not any(summary.mixed for summary in facts.summaries.values())
    # The summary operation.
    summary = summary_document(factory, min_pixels=300, filter_name="all")
    assert summary["mixed_albums"] == 0 and summary["small_albums"] == 0
    assert summary["coverage"]["tracks_changed_since_read"] == 1
    # Tools' badge says it apart.
    state = read_tool_states(factory)["cover_facts"]
    assert "1 changed since its cover facts were read" in state.tooltip
    # Read cover facts and the write-time read select it.
    assert [target.record_id for target in select_targets(factory).targets] == [record]
    assert [target.record_id for target in stale_targets(factory)] == [record]
    assert CoverFactsStore(factory).counts()["stale"] == 1


# -- failed inspections stay out of the cover facts' scope ---------------------------------


def test_a_failed_inspection_is_out_of_the_cover_facts_scope(
    library: tuple[AutomationService, Path],
) -> None:
    """A zero-filled file whose inspection failed (status error, size 0) has no picture: the
    coverage never waits for it and no read selects it."""

    service, music = library
    broken = music / "B" / "02.flac"
    broken.write_bytes(b"\0" * 64)
    service.update_settings({"cover_facts_at_scan": "off"})
    service.scan(selected_files=[broken])
    with service.session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET status = 'error', size_bytes = 0 WHERE path = :p"),
            {"p": str(broken)},
        )
    factory = service.session_factory
    assert cover_facts_coverage(factory).tracks_in_scope == 3
    assert normalize_path(broken) not in {
        normalize_path(Path(target.path)) for target in select_targets(factory).targets
    }
    album_index.clear_album_caches()
    index = album_index.read_album_index(factory)
    assert album_index.read_album_facts(factory, index).coverage.tracks_in_scope == 3


# -- the setting ----------------------------------------------------------------------------


def test_the_setting_profiles_v71_and_v70_profiles_import_without_it(tmp_path: Path) -> None:
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert set(V08XP_PROFILE_FIELDS) == {"cover_facts_at_write"}
    assert UserSettings().cover_facts_at_write == "record"
    with pytest.raises(ValueError):
        UserSettings(cover_facts_at_write="sometimes")  # type: ignore[arg-type]
    service = SettingsProfileService()
    target = tmp_path / "profile.json"
    service.export(UserSettings(cover_facts_at_write="skip"), target)
    document: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["cover_facts_at_write"] == "skip"
    assert service.preview_import(target, UserSettings()).settings.cover_facts_at_write == "skip"
    # v70 (0.8.14) predates it: the current value stays, and the field may not appear.
    document["schema"] = "mp3-cleaner-settings-profile-v70"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        _settings_profile.V0838_PROFILE_FIELDS
        | _settings_profile.V0839_PROFILE_FIELDS
        | _settings_profile.V0840_PROFILE_FIELDS
        | _settings_profile.V0841CXQ_PROFILE_FIELDS
        | _settings_profile.V0842CXY_PROFILE_FIELDS
        | _settings_profile.V0843_PROFILE_FIELDS
        | _settings_profile.V0844_PROFILE_FIELDS
        | _settings_profile.V0845LV_PROFILE_FIELDS
        | _settings_profile.V0846TP_PROFILE_FIELDS
        | _settings_profile.V0846DW_PROFILE_FIELDS
        | _settings_profile.V0847GT_PROFILE_FIELDS
        | _settings_profile.V0849TK_PROFILE_FIELDS
        | _settings_profile.V0850PN_PROFILE_FIELDS
        | _settings_profile.V0851SS_PROFILE_FIELDS
        | _settings_profile.V0852_HOME_PROFILE_FIELDS
        | _settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | _settings_profile.V0853_PROFILE_FIELDS
        | _settings_profile.V0854_PROFILE_FIELDS
        | _settings_profile.V0856_PROFILE_FIELDS
        | _settings_profile.V0858_PROFILE_FIELDS
        | _settings_profile.V0859_PROFILE_FIELDS
        | _settings_profile.V0860_PROFILE_FIELDS
        | _settings_profile.V0861_PROFILE_FIELDS
        | _settings_profile.V0862_PROFILE_FIELDS
        | _settings_profile.V0863_PROFILE_FIELDS
        | _settings_profile.V0864_PROFILE_FIELDS
        | _settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | _settings_profile.V0910_PROFILE_FIELDS
        | _settings_profile.V0920_PROFILE_FIELDS
        | _settings_profile.V0940_PROFILE_FIELDS
        | _settings_profile.V0950_PROFILE_FIELDS
        | _settings_profile.V0960_PROFILE_FIELDS
        | _settings_profile.V0980_PROFILE_FIELDS
        | _settings_profile.V0990_PROFILE_FIELDS
        | _settings_profile.V09100_PROFILE_FIELDS
        | _settings_profile.V0911_PROFILE_FIELDS
        | _settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    document["settings"]["duplicate_copies_analysis_workers"] = 3
    del document["settings"]["cover_facts_at_write"]
    for field in (
        *V08XK_PROFILE_FIELDS,
        *V08XL_PROFILE_FIELDS,
        *V08XP2_PROFILE_FIELDS,
        *V08XT_PROFILE_FIELDS,
        *V08XF_PROFILE_FIELDS,
        *V08XRC_PROFILE_FIELDS,
        *V08XC_PROFILE_FIELDS,
        *V08XD_PROFILE_FIELDS,
        *V08XY_PROFILE_FIELDS,
        *V08XH_PROFILE_FIELDS,
        *V08XZ_PROFILE_FIELDS,
        *V08XAC_PROFILE_FIELDS,
        *V0836LM_PROFILE_FIELDS,
        *V0836DQ_PROFILE_FIELDS,
        *V0837_PROFILE_FIELDS,
    ):  # v72, v73 are newer still
        del document["settings"][field]
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = service.preview_import(target, UserSettings(cover_facts_at_write="skip"))
    assert kept.settings.cover_facts_at_write == "skip"
    assert not any(change.field == "cover_facts_at_write" for change in kept.changes)


def test_the_setting_has_its_interfaces(tmp_path: Path) -> None:
    from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
    from beatneat.ui.setting_details import SETTING_DETAILS
    from beatneat.ui.settings_layout import placement

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        settings = service.invoke("settings.get")
        updated = service.update_settings({"cover_facts_at_write": "skip"})
    finally:
        service.close()
    assert "cover_facts_at_write" in json.dumps(settings)
    assert updated["cover_facts_at_write"] == "skip"
    reference = {row.field: row for row in SETTINGS_REFERENCE}["cover_facts_at_write"]
    assert reference.control == "coverFactsAtWriteComboBox"
    assert "cover_facts_at_write" in SETTING_DETAILS
    placed = placement("cover_facts_at_write")
    assert (placed.group, placed.section, placed.tier) == ("covers", "cover_checks", "advanced")
