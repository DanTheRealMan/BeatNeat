"""0.9.9: a check that runs without the page saves what the page would save.

The deep check-up's result takes the place of the page's in Tools. Each case here runs the page's
own check and the deep check on the same library (synthetic files or a synthetic Plex) and compares
the saved numbers: what can be put right, what was not read, and what stays wrong.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update
from tests.ui import test_v099_honest_j as art
from tests.ui.tool_pages import idle, open_page
from tests.unit.application.test_v0743_folder_art import write_track
from tests.unit.automation import test_v0744_plex_album_duplicates as plex_albums
from tests.unit.automation import test_v0746_artist_names as names
from tests.unit.automation import test_v0750_release_identity as identity
from tests.unit.automation import test_v0753_credits_repair as credit_roles
from tests.unit.automation import test_v0757_comment_frames as comments
from tests.unit.automation import test_v0762_plex_artist_repair as plex_artists
from tests.unit.automation import test_v0790b_content_mismatch as formats

from beatneat.application import folder_covers, uat_seed
from beatneat.application.page_check_counts import PageCounts
from beatneat.application.tool_states import read_tool_states
from beatneat.automation import release_id_operations
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.checkup_operations import run_deep_checkup
from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
from beatneat.automation.plex_artist_repair_operations import invalidate_plex_artist_cache
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.ui.album_duplicates_tool import AlbumDuplicatesTool
from beatneat.ui.artist_names_tool import ArtistNamesTool
from beatneat.ui.content_mismatch_tool import ContentMismatchTool
from beatneat.ui.earlier_writes_tools import CommentFramesTool, CreditsTool
from beatneat.ui.plex_artists_tool import PlexArtistsTool
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tools_list import row_facts
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace


@dataclass(frozen=True)
class Case:
    adapter: Callable[[], Any]
    library: Callable[[Path, pytest.MonkeyPatch], AutomationService]


def _tagged_seed(monkeypatch: pytest.MonkeyPatch, tag: Callable[[Path], None]) -> None:
    original = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        original(path)
        tag(path)

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)


def _release_ids(base: Path, monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    _tagged_seed(monkeypatch, identity.picard)
    return identity._written_library(base, monkeypatch, "honest")[0]


def _credits(base: Path, monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    _tagged_seed(monkeypatch, credit_roles._credits)
    return credit_roles._written(base, monkeypatch, journal=True, copy=False)[0]


def _comment_frames(base: Path, monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    return comments._written(base, monkeypatch, name="honest")[0]


def _other_format(base: Path, _monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(base / "app"))
    music = base / "Music"
    formats._aac(music / "Ferry" / "Ferry - Tide.mp3")
    taken = formats._aac(music / "Ferry" / "Ferry - Taken.mp3", title="Taken")
    taken.with_suffix(".m4a").write_bytes(b"already here")
    formats.write_mp2(music / "Act" / "01 Real.mp3", layer=3, tags={"title": "Real"})
    service.add_root(music)
    service.scan(roots=[music])
    return service


def _artist_names(base: Path, _monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    service, folder, _plex = names._library(base)
    names.write_mp3(
        folder / "More" / "Several.mp3",
        title="Several",
        artist="Ada; Bix",
        album_artist="Ada; Bix",
        album="More",
    )
    service.scan(roots=[folder])
    return service


def _plex_artists(base: Path, _monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    return plex_artists._library(base)[0]


def _plex_albums(base: Path, _monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    return plex_albums._library(base)[0]


CASES = {
    "artist_names": Case(ArtistNamesTool, _artist_names),
    "release_ids": Case(ReleaseIdsTool, _release_ids),
    "credits": Case(CreditsTool, _credits),
    "comment_frames": Case(CommentFramesTool, _comment_frames),
    "content_mismatch": Case(ContentMismatchTool, _other_format),
    "plex_artists": Case(PlexArtistsTool, _plex_artists),
    "album_duplicates": Case(AlbumDuplicatesTool, _plex_albums),
}


@pytest.fixture(autouse=True)
def _nothing_kept() -> Iterator[None]:
    def forget() -> None:
        invalidate_album_catalog_cache()
        invalidate_artist_name_model_cache()
        invalidate_plex_artist_cache()

    forget()
    yield
    forget()


def _files(service: AutomationService) -> list[Path]:
    with service.session_factory() as session:
        return [Path(path) for (path,) in session.query(InventoryRecordModel.path)]


def _mark(service: AutomationService, status: str) -> None:
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(status=status))


def _page_check(qtbot: Any, service: AutomationService, adapter: Any) -> tuple[int, int, int, str]:
    page, _ = open_page(qtbot, service, adapter)
    saved: list[tuple[int, str]] = []
    page.audited.connect(lambda _key, found, summary: saved.append((found, summary)))
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(saved))
    left = page.left_open
    return saved[-1][0], left.unread, left.unsolved, saved[-1][1]


def _numbers(record: ToolAuditRecord) -> tuple[int, int, int]:
    return record.found, record.unread, record.unsolved


@pytest.mark.parametrize(
    "files", ["there", "gone from the disk", "failed at the scan", "changed since the scan"]
)
@pytest.mark.parametrize("key", CASES)
def test_the_deep_check_saves_what_the_page_would_save(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, files: str
) -> None:
    case = CASES[key]
    service = case.library(tmp_path, monkeypatch)
    if key == "album_duplicates":
        settings = service._configured_plex()[0]  # that library's Plex is not in its settings
        monkeypatch.setattr(service, "_settings", lambda: settings)
    try:
        if files == "gone from the disk":
            for path in _files(service):
                path.unlink(missing_ok=True)
        elif files == "failed at the scan":
            _mark(service, "error")
        elif files == "changed since the scan":
            for path in _files(service):
                if path.exists():
                    os.utime(path, (path.stat().st_atime + 60, path.stat().st_mtime + 60))
        _nothing_kept_now()
        page = _page_check(qtbot, service, case.adapter())
        _nothing_kept_now()
        item = run_deep_checkup(service, service._settings(), checks=[key])["items"][0]
        with service.session_factory() as session:
            saved = ToolAuditRepository(session).load_all()[key]
        assert _numbers(saved) == page[:3], (saved, page)
        words = saved.summary
        assert not saved.found or words.startswith(str(saved.found)), words
        # As on the page, no "Nothing to repair" while something is open.
        assert saved.clear or not words.startswith(("No", "Every")), words
        assert (item["found"], item["unread"], item["unsolved"]) == page[:3]
        badge = row_facts(key, read_tool_states(service.session_factory)[key]).badge
        assert badge is not None
        if any(page[:3]):
            assert not badge.text.startswith("OK"), badge.text
        if key == "artist_names":
            # It compares what the last scan read: of a file that went since, that is all.
            assert page[1] == (1 if files != "failed at the scan" else len(_files(service)))
        elif files not in {"there", "changed since the scan"} and key not in {
            "plex_artists",
            "album_duplicates",
        }:
            assert page[1] and not saved.clear
    finally:
        service.close()


def _nothing_kept_now() -> None:
    invalidate_album_catalog_cache()
    invalidate_artist_name_model_cache()
    invalidate_plex_artist_cache()


@pytest.mark.parametrize("changed", [False, True], ids=["repaired", "a file changed before it"])
def test_a_repair_of_the_page_keeps_its_result_true(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: bool
) -> None:
    """The files changed after the check, but it was BeatNeat's own repair, and the page counted
    again. A change by someone else before it stays a reason to check again."""

    service = _release_ids(tmp_path, monkeypatch)
    calls = ToolsCallbacks(lambda _key: None, lambda _topic: None, lambda: None, lambda _key: None)
    workspace = ToolsWorkspace(
        service.session_factory,
        lambda: service,
        calls,
        plex_enabled=lambda: False,
        defer_reads=lambda: True,
        confirm=lambda *_args: True,
    )
    qtbot.addWidget(workspace)
    try:
        workspace.open_tool("release_ids")
        page = workspace.run_page
        page.audit_button.click()
        idle(qtbot, page, lambda: page.check_complete and page._audited_at is not None)
        assert page._audit_total_found
        if changed:
            with service.session_factory.begin() as session:
                session.execute(
                    update(InventoryRecordModel).values(
                        size_bytes=InventoryRecordModel.size_bytes + 1
                    )
                )
                session.execute(
                    update(InventoryRecordModel).values(
                        size_bytes=InventoryRecordModel.size_bytes - 1
                    )
                )
        page.set_checked([row.key for row in page.rows if row.selectable])
        page.apply_button.click()
        idle(qtbot, page, lambda: page._applied is not None)
        left = page.left_open
        found = page._audit_total_found
        facts = row_facts("release_ids", read_tool_states(service.session_factory)["release_ids"])
        assert facts.badge is not None and page._applied.written
        said = facts.badge.text
        assert ("files changed since" in said) == changed, (said, page.headline_label.text())
        if not changed:
            open_files = left.unread or left.unsolved
            assert said.startswith(
                f"{found} to" if found else f"{open_files} " if open_files else "OK"
            )
    finally:
        workspace.shutdown()
        service.close()


def test_the_deep_check_goes_on_with_all_its_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stop between two files loses no number, and says none twice."""

    service = _release_ids(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(release_id_operations, "CHECK_CHUNK", 1)
        for path in _files(service)[:1]:
            path.unlink()
        whole = run_deep_checkup(service, service._settings(), checks=["release_ids"])["items"][0]
        lines: list[str] = []
        part = run_deep_checkup(
            service,
            service._settings(),
            checks=["release_ids"],
            progress=lambda _done, _total, line: lines.append(line),
            is_cancelled=lambda: sum("Release IDs" in line for line in lines) > 1,
        )
        assert part["cancelled"] and not part["items"]
        done = run_deep_checkup(
            service, service._settings(), checks=["release_ids"], previous_result=part
        )
        numbers = ("found", "unread", "unsolved", "summary")
        assert [done["items"][0][name] for name in numbers] == [whole[name] for name in numbers]
    finally:
        service.close()


def _same_cover(root: Path) -> Path:
    return art._album(root, "Right")


def _better_image(root: Path) -> Path:
    folder = art._album(root, "Better", cover=art._SMALL)
    (folder / "Folder.jpg").write_bytes(art._BIG)
    return folder


def _no_covers(root: Path) -> Path:
    folder = root / "Bare"
    write_track(folder / "01 Tide.mp3", album="Bare", artist="Mara Quill")
    (folder / "Folder.jpg").write_bytes(art._BIG)
    return folder


def _one_track_differs(root: Path) -> Path:
    folder = art._album(root, "Differs")
    write_track(folder / "03 Tide.mp3", album="Differs", artist="Mara Quill", cover=art._OTHER)
    return folder


def _other_image(root: Path) -> Path:
    folder = art._album(root, "Other")
    (folder / "Folder.jpg").write_bytes(art.cover_image(9, size=1400))
    return folder


def _small_everywhere(root: Path) -> Path:
    return art._album(root, "Small", cover=art.cover_image(3, size=200))


def _backdrop(root: Path) -> Path:
    folder = art._album(root, "Backdrop")
    (folder / "background.jpg").write_bytes(b"no picture")
    return folder


FOLDERS: dict[str, tuple[Callable[[Path], Path], tuple[int, int, int]]] = {
    "the same cover everywhere": (_same_cover, (0, 0, 0)),
    "a better image in the folder": (_better_image, (1, 0, 0)),
    "tracks without a cover": (_no_covers, (1, 0, 0)),
    "one track has another cover": (_one_track_differs, (1, 0, 0)),
    "another image in the folder": (_other_image, (1, 0, 0)),
    "a cover that is too small": (_small_everywhere, (1, 0, 0)),
    "a background picture": (_backdrop, (0, 0, 0)),
    "an image for several albums": (art._shared, (1, 0, 0)),
}


def _both_checks(qtbot: Any, service: AutomationService) -> tuple[ToolAuditRecord, tuple[Any, ...]]:
    page = _page_check(qtbot, service, FolderArtworkTool())
    run_deep_checkup(service, service._settings(), checks=["folder_art"])
    with service.session_factory() as session:
        return ToolAuditRepository(session).load_all()["folder_art"], page


@pytest.mark.parametrize("known", ["read before", "read now", "changed since"])
@pytest.mark.parametrize("name", FOLDERS)
def test_the_deep_check_compares_covers_as_the_page_does(
    qtbot: Any, tmp_path: Path, name: str, known: str
) -> None:
    """The covers of the tracks come from the saved cover facts, but only while they are true."""

    make, expected = FOLDERS[name]
    music = tmp_path / "Music"
    folder = make(music)
    service = art._open(tmp_path)
    try:
        art._library(service, music)
        if known != "read now":
            service.scan(roots=[music])
            run_deep_checkup(service, service._settings(), checks=["cover_facts"])
        if known == "changed since":
            for path in folder.glob("*.mp3"):
                write_track(path, album="New", artist="Mara Quill", cover=art._BIG)
            (folder / "Folder.jpg").write_bytes(art._BIG)
            expected = (0, 0, 0)
        saved, page = _both_checks(qtbot, service)
        assert _numbers(saved) == page[:3] == expected, (saved, page)
        assert saved.clear == (expected == (0, 0, 0))
    finally:
        service.close()


@pytest.mark.parametrize("name", art.WAYS)
def test_the_deep_check_counts_a_folder_without_an_answer(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    way, music = art.WAYS[name], tmp_path / "Music"
    art._album(music, "Glass Orchard")
    odd = art._album(music, "Harbour Lights")
    service = art._open(tmp_path)
    try:
        art._library(service, music)
        monkeypatch.setattr(folder_covers, "MAX_COMPARED_TRACKS", 2 if "many" in name else 256)
        with way.make(service, odd, monkeypatch):
            saved, page = _both_checks(qtbot, service)
        assert _numbers(saved) == page[:3], (saved, page)
        assert saved.found == 0 and saved.unread + saved.unsolved == 1 and not saved.clear
    finally:
        service.close()


@pytest.mark.parametrize("away", ["one of two", "all", "none is saved"])
def test_the_deep_check_counts_a_library_folder_that_is_away(
    qtbot: Any, tmp_path: Path, away: str
) -> None:
    music = tmp_path / "Music"
    art._album(music, "Glass Orchard")
    service = art._open(tmp_path)
    try:
        if away != "none is saved":
            there = (music,) if away == "one of two" else ()
            art._library(service, *there, away=(tmp_path / "Away",))
            saved, page = _both_checks(qtbot, service)
            assert _numbers(saved) == page[:3] == (0, 1, 0), (saved, page)
        else:
            # Nothing was checked: that takes no result away.
            before = ToolAuditRecord(datetime.now(UTC), 3, "3 folders to look at")
            with service.session_factory.begin() as session:
                ToolAuditRepository(session).save("folder_art", before)
            result = run_deep_checkup(service, service._settings(), checks=["folder_art"])
            assert result["items"][0]["status"] == "unavailable"
            with service.session_factory() as session:
                kept = ToolAuditRepository(session).load_all()["folder_art"]
            assert (kept.at, kept.found, kept.summary) == (before.at, before.found, before.summary)
    finally:
        service.close()


def test_the_deep_check_reads_the_folder_whose_image_was_moved(qtbot: Any, tmp_path: Path) -> None:
    """After a move to recovery the page still asks whether each album has a cover of its own."""

    music = tmp_path / "Music"
    shared = art._shared(music)
    write_track(shared / "9 Song.mp3", album="Night Ferry", artist="Mara Quill")
    service = art._open(tmp_path)
    try:
        art._library(service, music)
        plan = service.preview_folder_art_quarantine([shared])
        service.execute_folder_art_quarantine([shared], confirmation_id=plan["confirmation_id"])
        assert not (shared / "Folder.jpg").exists()
        saved, page = _both_checks(qtbot, service)
        assert _numbers(saved) == page[:3] == (0, 0, 1), (saved, page)
    finally:
        service.close()


def test_a_record_names_what_is_left_open() -> None:
    record = PageCounts(0, "Nothing to repair", unread=2, unsolved=1).record(datetime.now(UTC))
    assert record.summary == "1 can't be put right here · 2 not checked"
    assert not record.clear
    assert PageCounts(0, "Nothing to repair").record(datetime.now(UTC)).clear
