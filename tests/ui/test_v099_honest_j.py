"""0.9.9: Folder artwork and Write a cover say "all right" only of what they really checked.

One table for each tool: every way an item can go unchecked, or stay wrong, times the scopes. None
of them may show the all-clear: in the heading, the steps, the empty list, the saved check or
beside it. The real services over synthetic files.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from tests.ui.tool_pages import apply, idle, open_page
from tests.unit.application.test_v0743_folder_art import cover_image, write_track
from tests.unit.automation.test_v099b_left_out import held_open, mark

from beatneat.application.folder_art import FolderArtAuditService
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui import folder_art_review, tool_adapters_folder_art, write_cover_page
from beatneat.ui.folder_art_panel import FolderArtworkPanel
from beatneat.ui.folder_art_sheet import cover_words
from beatneat.ui.tool_adapters_folder_art import QUARANTINE, FolderArtworkTool, lane_of
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW
from beatneat.ui.write_cover_page import WriteCoverTool

_WINDOWS = sys.platform == "win32"
_BIG, _SMALL, _OTHER = (cover_image(3, size=side) for side in (1400, 300, 900))
_ALL_CLEAR = "No folder needs a new cover"


def _open(tmp_path: Path, **settings: Any) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    base: UserSettings = service._settings()
    recovery = tmp_path / "Recovery"
    recovery.mkdir()
    kept = base.model_copy(
        update={
            "backup_strategy": "full_file",
            "backup_directory": str(recovery),
            "embed_artwork": True,
            **settings,
        }
    )
    service._settings = lambda: kept  # type: ignore[method-assign]
    return service


def _library(service: AutomationService, *folders: Path, away: tuple[Path, ...] = ()) -> None:
    with service.session_factory.begin() as session:
        roots = RootRepository(session)
        for folder in folders:
            roots.upsert_root(ScanRoot(folder), available=True)
        for folder in away:
            roots.upsert_root(ScanRoot(folder), available=False)


def _said(qtbot: Any, page: ToolRunPage) -> str:
    """Check the chosen scope; everything the page and the saved check then say of the result."""

    saved: list[Any] = []
    page.audited.connect(lambda *args: saved.append(args))
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(saved))
    page.audited.disconnect()
    shell = page._view.shell  # type: ignore[union-attr]
    return " | ".join(
        [
            shell.summary.headline_label.text(),
            shell.summary.note_label.text(),
            *(fact.text() for fact in shell.steps.facts),
            page.empty_state.state.message(),
            page.selection_label.text(),
            shell.outcome.message_label.text(),
            str(saved[-1]),
        ]
    )


def _heading(page: ToolRunPage) -> str:
    return str(page.headline_label.text())


# Folder artwork ---------------------------------------------------------------------------------


def _album(root: Path, name: str, *, tracks: int = 2, cover: bytes = _BIG, **tags: Any) -> Path:
    """An album folder whose tracks all have the cover that Folder.jpg shows."""

    folder = root / name
    for number in range(1, tracks + 1):
        values = {"album": name, "artist": "Mara Quill", **tags}
        write_track(folder / f"{number:02} Tide.mp3", cover=cover, **values)
    (folder / "Folder.jpg").write_bytes(cover)
    return folder


def _shared(root: Path) -> Path:
    """Three albums in one folder, with one image for them all."""

    folder = root / "Various"
    for number, album in enumerate(("Paper Moons", "Low Tide Radio", "Orchid Avenue")):
        write_track(folder / f"{number} Song.mp3", album=album, artist="Mara Quill", cover=_BIG)
    (folder / "Folder.jpg").write_bytes(_BIG)
    return folder


class Way(NamedTuple):
    """A way a folder goes unchecked or stays wrong: what the heading and the step then say, why
    its card says so, and how it comes to that."""

    said: str
    step: str
    why: str
    make: Callable[[Any, Path, pytest.MonkeyPatch], AbstractContextManager[Any]]


def _files(write: Callable[[Path], object]) -> Callable[..., AbstractContextManager[Any]]:
    def make(_service: Any, folder: Path, _patch: pytest.MonkeyPatch) -> Any:
        write(folder)
        return nullcontext()

    return make


def _refuse(folder: Path, *, after: int = 0) -> Any:
    """``list_folder`` without this folder, from its call number ``after`` on."""

    real, calls = FolderArtAuditService.list_folder, iter(range(1_000))

    def listing(self: Any, asked: Path) -> Any:
        found = real(self, asked)
        if asked != folder or next(calls) < after:
            return found
        return replace(found, error="Access is denied", art_files=(), audio_files=())

    return listing


def _unlisted(_service: Any, folder: Path, patch: pytest.MonkeyPatch) -> Any:
    patch.setattr(FolderArtAuditService, "list_folder", _refuse(folder))
    return nullcontext()


def _lost_on_the_way(_service: Any, folder: Path, patch: pytest.MonkeyPatch) -> Any:
    patch.setattr(FolderArtAuditService, "list_folder", _refuse(folder, after=1))
    return nullcontext()


def _held_track(service: Any, folder: Path, _patch: pytest.MonkeyPatch) -> Any:
    service.scan(selected_files=sorted(folder.glob("*.mp3")))
    return held_open(folder / "02 Tide.mp3")


def _by_hand(service: Any, folder: Path, _patch: pytest.MonkeyPatch) -> Any:
    kept = service._settings().model_copy(update={"intake_folders": (str(folder),)})
    service._settings = lambda: kept
    return nullcontext()


def _mixed_by_hand(service: Any, folder: Path, patch: pytest.MonkeyPatch) -> Any:
    write_track(folder / "03 Tide.mp3", album="Paper Moons", artist="Mara Quill", cover=_BIG)
    return _by_hand(service, folder, patch)


def _too_many(_service: Any, folder: Path, patch: pytest.MonkeyPatch) -> Any:
    patch.setattr(folder_art_review, "MAX_REVIEW_TRACKS", 2)
    write_track(folder / "03 Tide.mp3", album=folder.name, artist="Mara Quill", cover=_BIG)
    return nullcontext()


def _one_title(folder: Path) -> None:
    """One album title by three artists and no album artist: several albums, by their tags."""

    for number, artist in enumerate(("Hollow Pines", "The Ferry Lights")):
        write_track(folder / f"1{number} Song.mp3", album=folder.name, artist=artist, cover=_BIG)


_READ = ("1 could not be read", "1 not checked")
_FILE = "1 file in this folder could not be read"
WAYS = {
    "a track with broken tags": Way(
        *_READ,
        _FILE,
        _files(
            lambda folder: (folder / "02 Tide.mp3").write_bytes(
                b"ID3\x03\x00\x00\x7f\x7f\x7f\x7f" + b"\x00" * 40
            )
        ),
    ),
    "a folder image nobody can read": Way(
        *_READ, _FILE, _files(lambda folder: (folder / "Folder.jpg").write_bytes(b"not a picture"))
    ),
    "a folder lost on the way": Way(*_READ, "Access is denied", _lost_on_the_way),
    "a folder that can't be listed": Way(*_READ, "Access is denied", _unlisted),
    "a folder managed by hand": Way(
        "1 left out by a setting", "1 not checked", "You manage this folder by hand", _by_hand
    ),
    "several albums, managed by hand": Way(
        "1 left out by a setting", "1 not checked", "You manage it by hand", _mixed_by_hand
    ),
    "a track without an album": Way(
        "1 without one clear album",
        "1 not checked",
        "could not tell that these tracks are one album",
        _files(lambda folder: write_track(folder / "03 Tide.mp3", album=None, cover=_BIG)),
    ),
    "too many tracks": Way("1 not checked", "1 not checked", "more than 2 tracks", _too_many),
    "one title by several artists": Way(
        "1 can't be put right here",
        "1 can't be put right here",
        "holds 3 albums that share its image",
        _files(_one_title),
    ),
    **({"a track that is held open": Way(*_READ, _FILE, _held_track)} if _WINDOWS else {}),
}


@pytest.mark.parametrize("scope", ["the library", "a folder and below", "one folder"])
@pytest.mark.parametrize("name", WAYS)
def test_no_folder_goes_unchecked_without_a_word(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, scope: str
) -> None:
    way, music = WAYS[name], tmp_path / "Music"
    _album(music, "Glass Orchard")
    odd = _album(music, "Harbour Lights")
    service = _open(tmp_path)
    try:
        _library(service, music)
        with way.make(service, odd, monkeypatch):
            page, _specs = open_page(qtbot, service, FolderArtworkTool())
            if scope != "the library":
                one = scope == "one folder"
                page.set_filter_values({"folder": str(odd if one else music), "recursive": not one})
            words = _said(qtbot, page)
            right = 0 if scope == "one folder" else 1
            assert _ALL_CLEAR not in words and "Nothing found" not in words, words
            assert _heading(page) == way.said, words
            assert page.steps.fact(PAGE_REVIEW) == way.step, words
            assert page._audit_total_found == 0 and page.left_open
            # The button, the steps and the note count the same folders.
            read = right + page.left_open.unsolved
            assert page.steps.fact(PAGE_CHECK) == (f"{read} read"), words
            assert f"{read} folder{'' if read == 1 else 's'} checked" in page.note_label.text()
            # The folder is named with its reason, takes no tick, and can be listed alone.
            left = [row for row in page.rows if row.unread or row.unsolved]
            assert [row.key for row in left] == [str(odd)] and way.why in left[0].why, left
            assert not left[0].selectable and not left[0].needs_choice
            panel = page.picture_panel
            assert isinstance(panel, FolderArtworkPanel)
            page._view._toggle_open()  # type: ignore[union-attr]
            assert [
                panel.sheet.model.row(at).key for at in range(panel.sheet.model.rowCount())
            ] == [  # type: ignore[union-attr]
                str(odd)
            ]
            assert page.select_key(str(odd)) and way.why in panel.reason.text()
            assert not panel._choice.isVisibleTo(page)
    finally:
        service.close()


def test_the_all_clear_is_still_said_when_every_folder_was_read(qtbot: Any, tmp_path: Path) -> None:
    music = tmp_path / "Music"
    right = _album(music, "Glass Orchard")
    # An artist's picture above the albums, and an album without an image file: nothing to check.
    (music / "Folder.jpg").write_bytes(_BIG)
    write_track(music / "Hollow Pines" / "01 Cinder.mp3", album="Hollow Pines", cover=_BIG)
    service = _open(tmp_path)
    try:
        _library(service, music)
        page, _specs = open_page(qtbot, service, FolderArtworkTool())
        for folder, below, read in (("", True, 2), (str(music), True, 2), (str(right), False, 1)):
            page.set_filter_values({"folder": folder, "recursive": below})
            words = _said(qtbot, page)
            assert _heading(page) == _ALL_CLEAR and not page.left_open, words
            assert page.steps.fact(PAGE_REVIEW) == "Nothing found"
            assert page.steps.fact(PAGE_CHECK) == f"{read} read"
        # A scope without any image file is not all right: there was nothing to check.
        page.set_filter_values({"folder": str(music / "Hollow Pines"), "recursive": True})
        words = _said(qtbot, page)
        assert _ALL_CLEAR not in words and _heading(page) == "No folder here has an image file"
    finally:
        service.close()


def test_a_shared_image_is_a_folder_to_look_at(qtbot: Any, tmp_path: Path) -> None:
    """The page can move it to recovery: it is found, until that is done, and again after Undo."""

    music = tmp_path / "Music"
    _album(music, "Glass Orchard")
    shared = _shared(music)
    service = _open(tmp_path)
    try:
        _library(service, music)
        page, _specs = open_page(qtbot, service, FolderArtworkTool())
        words = _said(qtbot, page)
        assert _heading(page) == "1 folder to look at" and _ALL_CLEAR not in words, words
        assert page.steps.fact(PAGE_REVIEW) == "1 found" and not page.left_open
        # The list opens where the found folder is.
        assert [row.key for row in page.visible_rows()] == [str(shared)]
        assert page.select_key(str(shared))
        page.run_action(QUARANTINE)
        idle(qtbot, page)
        assert not (shared / "Folder.jpg").exists()
        assert _heading(page) == _ALL_CLEAR and page.steps.fact(PAGE_REVIEW) == "Nothing found"
        page.undo()
        idle(qtbot, page, lambda: (shared / "Folder.jpg").exists())
        assert _heading(page) == "1 folder to look at"
    finally:
        service.close()


@pytest.mark.parametrize("how", ["away at the last scan", "gone since the last scan"])
def test_a_library_folder_that_is_away_takes_the_all_clear(
    qtbot: Any, tmp_path: Path, how: str
) -> None:
    music, away = tmp_path / "Music", tmp_path / "Away"
    _album(music, "Glass Orchard")
    service = _open(tmp_path)
    try:
        if how == "away at the last scan":
            _library(service, music, away=(away,))
        else:
            _library(service, music, away)
        covers = FolderArtworkTool.coverage(service, {})
        assert str(music) in covers and (how != "away at the last scan" or str(away) in covers)
        page, _specs = open_page(qtbot, service, FolderArtworkTool())
        words = _said(qtbot, page)
        assert _ALL_CLEAR not in words and "Nothing found" not in words, words
        assert _heading(page) == "1 could not be reached"
        assert page.steps.fact(PAGE_CHECK) == "1 read"
        assert page.steps.fact(PAGE_REVIEW) == "1 not checked"
        assert [row.key for row in page.rows if row.unread] == [str(away)]
        # Nobody knows whether it holds covers, so neither the card nor the drawer says "No cover".
        page._view._toggle_open()  # type: ignore[union-attr]
        assert page.select_key(str(away))
        panel: Any = page.picture_panel
        assert {panel.now.caption, panel.proposed.caption} == {"Not checked"}
        assert cover_words(page.rows[-1].payload) == "Not checked"
        # The folder that is there has its own answer.
        page.set_filter_values({"folder": str(music)})
        _said(qtbot, page)
        assert _heading(page) == _ALL_CLEAR and not page.left_open
    finally:
        service.close()


@pytest.mark.parametrize("away", [False, True], ids=["none is saved", "every one is away"])
def test_without_a_library_folder_nothing_is_right(qtbot: Any, tmp_path: Path, away: bool) -> None:
    service = _open(tmp_path)
    try:
        if away:
            _library(service, away=(tmp_path / "Music", tmp_path / "Other"))
        page, _specs = open_page(qtbot, service, FolderArtworkTool())
        if away:
            words = _said(qtbot, page)
            assert _heading(page) == "2 could not be reached" and _ALL_CLEAR not in words
            assert "No library folder is saved" not in FolderArtworkTool.coverage(service, {})
            return
        saved: list[Any] = []
        page.audited.connect(lambda *args: saved.append(args))
        page.audit_button.click()
        idle(qtbot, page)
        # Nothing was checked, so there is no result to keep.
        shell = page._view.shell  # type: ignore[union-attr]
        assert "No library folder is saved" in shell.outcome.message_label.text() and not saved
        assert _ALL_CLEAR not in _heading(page) and page.steps.fact(PAGE_REVIEW) != "Nothing found"
    finally:
        service.close()


def test_a_folder_that_is_gone_is_not_answered_by_the_one_above_it(
    qtbot: Any, tmp_path: Path
) -> None:
    music = tmp_path / "Music"
    _album(music, "Glass Orchard")
    (music / "Folder.jpg").write_bytes(_BIG)
    service = _open(tmp_path)
    try:
        page, _specs = open_page(qtbot, service, FolderArtworkTool())
        page.set_filter_values({"folder": str(music / "Gone"), "recursive": False})
        page.audit_button.click()
        idle(qtbot, page)
        # 0.9.10: the check stops at once and says why, before it reads anything.
        shell = page._view.shell  # type: ignore[union-attr]
        assert f"{music / 'Gone'} isn't there." in shell.outcome.message_label.text()
        assert _ALL_CLEAR not in _heading(page) and not page.rows
        assert page.steps.fact(PAGE_REVIEW) != "Nothing found"
    finally:
        service.close()


def test_every_folder_of_a_large_library_is_checked(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.8 cut the list at 5,000 folders and called that a check of the library. The list and
    the pictures of the folders are made up here; the audit, the page and its counts are not."""

    music, many = tmp_path / "Music", 5_120
    right, gone = _album(music, "Glass Orchard"), 120
    service = _open(tmp_path)
    try:
        _library(service, music)
        walk = FolderArtAuditService.audit_roots
        review = folder_art_review.build_folder_review

        def walked(self: Any, roots: Any, **kwargs: Any) -> Any:
            audit = walk(self, roots, **kwargs)
            (one,) = audit.folders
            return replace(
                audit,
                folders=tuple(replace(one, folder=music / f"{at:04}") for at in range(many)),
                errors=tuple((music / f"Gone {at}", "Access is denied") for at in range(gone)),
            )

        shown = review(
            service.session_factory,
            FolderArtAuditService(service.session_factory, intake_folders=())
            .analyze_folder(right)
            .document(),  # type: ignore[union-attr]
            service._settings(),
        )

        def made_up(_session: Any, item: Any, _settings: Any) -> Any:
            return replace(shown, folder=Path(item["folder"]), facts=item)

        monkeypatch.setattr(FolderArtAuditService, "audit_roots", walked)
        monkeypatch.setattr(tool_adapters_folder_art, "build_folder_review", made_up)
        page, _specs = open_page(qtbot, service, FolderArtworkTool())
        words = _said(qtbot, page)
        assert _heading(page) == f"{gone} could not be read" and _ALL_CLEAR not in words
        assert page.steps.fact(PAGE_CHECK) == "5,120 read" and page.checked_whole
        assert len(page.rows) == many + gone and page._next_page is None
        gone = 0
        assert _ALL_CLEAR in _said(qtbot, page) and page.checked_whole
        assert page.steps.fact(PAGE_CHECK) == "5,120 read"
    finally:
        service.close()


def test_a_walk_that_ended_at_its_limit_is_no_check_of_everything(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "Music"
    for name in ("Glass Orchard", "Harbour Lights", "Night Ferry"):
        _album(music, name)
    # The library folder itself and one album.
    walk = FolderArtAuditService.audit_roots
    monkeypatch.setattr(walk, "__kwdefaults__", {**walk.__kwdefaults__, "max_folders": 2})
    service = _open(tmp_path)
    try:
        _library(service, music)
        page, _specs = open_page(qtbot, service, FolderArtworkTool())
        words = _said(qtbot, page)
        assert _ALL_CLEAR not in words and "Nothing found" not in words, words
        assert _heading(page) == "2 not checked" and page.steps.fact(PAGE_CHECK) == "1 read"
        assert "more remain" in page.note_label.text() and not page.checked_whole
    finally:
        service.close()


@pytest.mark.parametrize("found", [0, 1])
def test_a_stopped_check_keeps_what_it_could_not_read(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, found: int
) -> None:
    music = tmp_path / "Music"
    for name in ("Glass Orchard", "Night Ferry"):
        _album(music, name)
    odd = _album(music, "Attic Tapes")
    write_track(odd / "03 Tide.mp3", album=None, cover=_BIG)
    if found:
        path = music / "Night Ferry" / "02 Tide.mp3"
        write_track(path, album="Night Ferry", artist="Mara Quill", cover=_OTHER)
    service = _open(tmp_path)
    try:
        _library(service, music)
        page, _specs = open_page(qtbot, service, FolderArtworkTool())
        reviews, read = [], folder_art_review.build_folder_review
        monkeypatch.setattr(tool_adapters_folder_art, "_READERS", 1)

        def reading(*args: Any, **kwargs: Any) -> Any:
            reviews.append(read(*args, **kwargs))
            if len(reviews) == 1:
                page._cancel.set()  # type: ignore[union-attr]
            return reviews[-1]

        monkeypatch.setattr(tool_adapters_folder_art, "build_folder_review", reading)
        page.audit_button.click()
        idle(qtbot, page, lambda: page._audit_summary is not None)
        assert not page.check_complete and page.steps.fact(PAGE_REVIEW) != "Nothing found"
        assert _ALL_CLEAR not in _heading(page)
        page.audit_button.click() if not page.audit_run.can_continue else (
            page.continue_button.click()
        )
        idle(qtbot, page, lambda: page.check_complete)
        left = "1 without one clear album"
        assert _heading(page) == (f"1 folder to look at · {left}" if found else left)
        assert page.left_open.unread == 1 and page.steps.fact(PAGE_CHECK) == "2 read"
    finally:
        service.close()


def test_a_write_beside_an_unread_folder_is_not_all_well(qtbot: Any, tmp_path: Path) -> None:
    """The write went well. The card is not green, and no heading says that nothing is left."""

    music = tmp_path / "Music"
    folder = _album(music, "Glass Orchard", cover=_SMALL)
    (folder / "Folder.jpg").write_bytes(_BIG)
    odd = _album(music, "Attic Tapes")
    write_track(odd / "03 Tide.mp3", album=None, cover=_BIG)
    service = _open(tmp_path)
    try:
        _library(service, music)
        service.scan(selected_files=sorted(folder.glob("*.mp3")))
        page, _specs = open_page(qtbot, service, FolderArtworkTool())
        _said(qtbot, page)
        assert _heading(page) == "1 folder to look at · 1 without one clear album"
        assert page.select_key(str(folder))
        page.picture_panel.use.click()  # type: ignore[union-attr]
        apply(qtbot, page)
        written = next(row for row in page.rows if row.key == str(folder))
        assert lane_of(written) == "current", (written.why, page.log.toPlainText())
        assert _heading(page) == "1 without one clear album"
        assert page.steps.fact(PAGE_REVIEW) == "1 not checked"
        assert page._view.shell.outcome.tone == "neutral"  # type: ignore[union-attr]
        page.undo()
        idle(qtbot, page, lambda: not page.undo_button.isEnabled())
        assert _heading(page) == "1 folder to look at · 1 without one clear album"
    finally:
        service.close()


def test_the_service_counts_what_it_left_open(tmp_path: Path) -> None:
    """The deep check-up asks the service: the same rule, without reading the covers."""

    music, away, by_hand = tmp_path / "Music", tmp_path / "Away", tmp_path / "Music" / "Inbox"
    _album(music, "Glass Orchard")
    _shared(music)
    _one_title(_album(music, "Night Ferry"))
    _album(music, "Inbox")
    write_track(_album(music, "Attic Tapes") / "03 Tide.mp3", album=None, cover=_BIG)
    (music / "Folder.jpg").write_bytes(_BIG)  # no tracks: nothing to check
    service = _open(tmp_path, intake_folders=(str(by_hand),))
    try:
        _library(service, music, away=(away,))
        for classification, total in (("all", 6), ("eligible", 1), ("mixed_album", 1)):
            result = service.audit_folder_art(classification=classification, limit=1)
            assert result["total"] == total and result["summary"]["eligible_folders"] == 1
            assert result["left_open"] == {"unread": 3, "unsolved": 1, "covers_not_compared": 1}
            # A caller that knows only the errors is told of the library folder too.
            assert result["error_count"] == 1
            assert result["errors"][0]["folder"] == str(away)
            assert result["errors"][0]["reason"] == "unreachable"
    finally:
        service.close()


# Write a cover ----------------------------------------------------------------------------------


def _tracks(tmp_path: Path) -> list[Path]:
    folder = tmp_path / "Music" / "Glass Orchard"
    return [
        write_track(
            folder / f"0{number} Tide.mp3", album="Glass Orchard", artist="Mara Quill", cover=_SMALL
        )
        for number in (1, 2)
    ]


@contextmanager
def _away(path: Path) -> Iterator[None]:
    aside = path.with_name(f"{path.name}.away")
    path.rename(aside)
    try:
        yield
    finally:
        aside.rename(path)


@contextmanager
def _content(path: Path, data: bytes) -> Iterator[None]:
    before = path.read_bytes()
    path.write_bytes(data)
    try:
        yield
    finally:
        path.write_bytes(before)


@contextmanager
def _unavailable(service: Any, path: Path) -> Iterator[None]:
    mark(service, "unavailable", path)
    try:
        yield
    finally:
        mark(service, "ok", path)


class TrackWay(NamedTuple):
    said: str
    make: Callable[[Any, Path], AbstractContextManager[Any]]


TRACK_WAYS = {
    "gone": TrackWay("{n} is no longer there", lambda _service, path: _away(path)),
    "empty": TrackWay("{n} could not be read", lambda _service, path: _content(path, b"")),
    "missing at the last scan": TrackWay("{n} not checked", _unavailable),
    **(
        {"held open": TrackWay("{n} could not be read", lambda _service, path: held_open(path))}
        if _WINDOWS
        else {}
    ),
}


@pytest.mark.parametrize("both", [False, True], ids=["one of two", "both"])
@pytest.mark.parametrize("name", TRACK_WAYS)
def test_no_track_goes_unchecked_without_a_word(
    qtbot: Any, tmp_path: Path, name: str, both: bool
) -> None:
    way, paths = TRACK_WAYS[name], _tracks(tmp_path)
    service = _open(tmp_path)
    try:
        service.scan(selected_files=paths)
        tool = WriteCoverTool(service._settings(), lambda: service, paths=paths)
        page, _specs = open_page(qtbot, service, tool)
        with way.make(service, paths[0]), way.make(service, paths[1]) if both else nullcontext():
            words = _said(qtbot, page)
        n = 2 if both else 1
        said = way.said.format(n=n).replace("2 is", "2 are")
        assert _heading(page) == (said if both else f"1 album · 1 track · {said}"), words
        assert page.steps.fact(PAGE_CHECK) == f"{2 - n} read", words
        assert page.steps.fact(PAGE_REVIEW) == (
            "2 not checked" if both else "1 found · 1 not checked"
        )
        assert "2 tracks in" not in words and "Nothing found" not in words
        left = [row for row in page.rows if row.unread]
        assert [row.key for row in left] == [
            write_cover_page.normalize_path(path) for path in paths[:n]
        ]
        # Why, in the row's own words, and not that a write left it unchecked.
        for row in left:
            assert not row.selectable and write_cover_page.reason_of(row) == row.why
            assert "last write" not in row.why
        words = _said(qtbot, page)
        assert _heading(page) == "1 album · 2 tracks" and not page.left_open, words
    finally:
        service.close()


def test_a_track_of_a_drive_that_is_away_was_not_reached(qtbot: Any, tmp_path: Path) -> None:
    paths = _tracks(tmp_path)
    service = _open(tmp_path)
    try:
        service.scan(selected_files=paths)
        tool = WriteCoverTool(service._settings(), lambda: service, paths=paths)
        page, _specs = open_page(qtbot, service, tool)
        with _away(paths[0].parent):
            _said(qtbot, page)
        assert _heading(page) == "2 could not be reached"
        assert page.steps.fact(PAGE_CHECK) == "0 read"
    finally:
        service.close()


def test_a_setting_that_keeps_the_covers_is_named(qtbot: Any, tmp_path: Path) -> None:
    paths = _tracks(tmp_path)
    service = _open(tmp_path, field_policy_cover="never_change")
    try:
        service.scan(selected_files=paths)
        tool = WriteCoverTool(service._settings(), lambda: service, paths=paths)
        page, _specs = open_page(qtbot, service, tool)
        words = _said(qtbot, page)
        assert _heading(page) == "2 stopped by a setting", words
        assert page.steps.fact(PAGE_CHECK) == "2 read" and page._audit_total_found == 0
    finally:
        service.close()


def test_a_track_the_library_has_never_seen_or_lost_is_counted(qtbot: Any, tmp_path: Path) -> None:
    paths = _tracks(tmp_path)
    service = _open(tmp_path)
    try:
        service.scan(selected_files=paths[:1])
        tool = WriteCoverTool(service._settings(), lambda: service, paths=paths)
        page, _specs = open_page(qtbot, service, tool)
        _said(qtbot, page)
        assert _heading(page) == "1 album · 1 track · 1 not checked"
        with service.session_factory() as session:
            known = write_cover_page.InventoryRepository(session).get_by_path(paths[0])
        assert known is not None
        # Two songs chosen in Library; one of them left it before the check.
        tool = WriteCoverTool(
            service._settings(), lambda: service, record_ids=(known.id, known.id + 1_000)
        )
        page, _specs = open_page(qtbot, service, tool)
        _said(qtbot, page)
        assert _heading(page) == "1 album · 1 track · 1 is no longer there"
        assert page.steps.fact(PAGE_CHECK) == "1 read"
    finally:
        service.close()


def test_a_paused_check_of_covers_counts_each_album_once(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _tracks(tmp_path)
    for name in ("Night Ferry", "Attic Tapes"):
        paths.append(
            write_track(
                tmp_path / "Music" / name / "01 Tide.mp3",
                album=name,
                artist="Mara Quill",
                cover=_BIG,
            )
        )
    service = _open(tmp_path)
    try:
        service.scan(selected_files=paths)
        paths[1].unlink()
        tool = WriteCoverTool(service._settings(), lambda: service, paths=paths)
        page, _specs = open_page(qtbot, service, tool)
        read, seen = tool._read_track, []

        def reading(*args: Any) -> Any:
            seen.append(args[1])
            if len(seen) == 2:
                page._cancel.set()  # type: ignore[union-attr]
            return read(*args)

        monkeypatch.setattr(tool, "_read_track", reading)
        page.audit_button.click()
        idle(qtbot, page, lambda: page._audit_summary is not None)
        assert not page.check_complete and page.left_open.unread == 1
        page.continue_button.click()
        idle(qtbot, page, lambda: page.check_complete)
        assert _heading(page) == "3 albums · 3 tracks · 1 is no longer there"
        assert page.steps.fact(PAGE_CHECK) == "3 read" and page.left_open.unread == 1
        assert seen == paths
    finally:
        service.close()


def test_a_check_without_a_track_finds_nothing_right(qtbot: Any, tmp_path: Path) -> None:
    service = _open(tmp_path)
    try:
        page, _specs = open_page(
            qtbot, service, WriteCoverTool(service._settings(), lambda: service)
        )
        saved: list[Any] = []
        page.audited.connect(lambda *args: saved.append(args))
        if page.audit_button.isEnabled():
            page.audit_button.click()
        idle(qtbot, page)
        assert not saved and page.steps.fact(PAGE_REVIEW) != "Nothing found"
    finally:
        service.close()


def test_what_a_cover_write_could_not_take_stays_open(qtbot: Any, tmp_path: Path) -> None:
    """One of the two tracks is gone: the other one gets its cover, and the page says so."""

    paths = _tracks(tmp_path)
    image = tmp_path / "new.jpg"
    image.write_bytes(_BIG)
    service = _open(tmp_path)
    try:
        service.scan(selected_files=paths)
        paths[1].unlink()
        tool = WriteCoverTool(service._settings(), lambda: service, paths=paths)
        page, _specs = open_page(qtbot, service, tool)
        _said(qtbot, page)
        group = page.rows[0].payload.group
        cover = tool.review_choice(paths[0], {"image_path": str(image)}, "new.jpg")
        tool.assign(group, cover, shared=False)
        page.update_review_rows(tool.adjust_rows(page.rows, page.query()))
        left = page.rows[1]
        assert left.unread and write_cover_page.reason_of(left) == left.why
        page.set_checked([page.rows[0].key])
        apply(qtbot, page)
        assert page._view.shell.outcome.tone == "neutral", page.log.toPlainText()  # type: ignore[union-attr]
        assert _heading(page) == "1 album · 1 track · 1 is no longer there"
        assert page.steps.fact(PAGE_CHECK) == "1 read"
    finally:
        service.close()
