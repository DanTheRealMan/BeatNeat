"""0.9.9: Folder artwork as a contact sheet with a compare drawer.

The library here is synthetic: the folders, their pictures and the write are made up, so a check
of a few thousand folders is quick and no file is touched. ``test_v0846_folder_art_page.py``
drives the same page over real files and the real service.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QPushButton
from tests.ui.tool_pages import apply, idle, open_page
from tests.unit.application.test_v0743_folder_art import cover_image, write_track

from beatneat.automation.desktop_server import DesktopServerDisconnected, DesktopServerRefused
from beatneat.config import UserSettings
from beatneat.ui import folder_art_panel, tool_adapters_folder_art
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.cover_only_run import ONE_REQUEST_TRACKS
from beatneat.ui.folder_art_panel import FolderArtworkPanel
from beatneat.ui.folder_art_review import FolderPicture, FolderReview, changed_tracks
from beatneat.ui.named_files import NAMED
from beatneat.ui.tool_adapters_folder_art import QUARANTINE, REPAIR, FolderArtworkTool
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_DONE, PAGE_REVIEW

MUSIC = Path("M:/Music")
# Settings that keep every old cover and update Plex after changes.
SETTINGS = UserSettings(backup_strategy="full_file", plex_enabled=True, plex_sync_mode="automatic")
_THUMBNAILS = tuple(cover_image(seed, size=96) for seed in range(12))
_ALBUMS = (
    ("Paper Moons", "Mara Quill"),
    ("Glass Orchard", "Mara Quill"),
    ("Low Tide Radio", "The Ferry Lights"),
    ("Orchid Avenue", "Hollow Pines"),
)


def cover(
    folder: Path, name: str, side: int, *, look: int = 0, kind: str = "embedded"
) -> FolderPicture:
    """A picture of ``side`` pixels. The same ``look`` is the same picture in another size."""

    fact = (f"{name}-{look}-{side}", f"{look * 0x1111111111111111:016x}", side, side, side * 100)
    file = folder / ("01 Cinder.mp3" if kind == "embedded" else name)
    thumbnail = _THUMBNAILS[look % len(_THUMBNAILS)]
    return FolderPicture(file, kind, fact, thumbnail, jpeg=True)  # type: ignore[arg-type]


def review(
    name: str,
    artist: str = "Mara Quill",
    *,
    now: int = 300,
    new: int = 1200,
    look: int = 1,
    tracks: int = 11,
    **changes: Any,
) -> FolderReview:
    """An album folder: ``now`` pixels in every track, ``new`` pixels in Folder.jpg."""

    folder = MUSIC / artist / name
    small = cover(folder, "track", now, look=look) if now else None
    best = cover(folder, "Folder.jpg", new, look=look, kind="file") if new else None
    base = FolderReview(
        folder=folder,
        facts={
            "folder": str(folder),
            "classification": "single_album",
            "album_count": 1,
            "manual_lane": False,
            "untitled_track_count": 0,
            "unread_track_count": 0,
            "eligible_for_quarantine": False,
            "albums": [{"album": name, "album_artist": artist}],
            "albums_without_embedded_cover": 0,
        },
        paths=tuple(folder / f"{index + 1:02} Cinder.mp3" for index in range(tracks)),
        now=small or best,
        candidates=tuple(filter(None, (best, small))),
        counts=((small, tracks),) if small else (),
        distinct_pictures=1,
        preferred_pixels=600,
        cap=1400,
        preserve_original=True,
        save_back=False,
        save_discs=False,
        plex_enabled=True,
        sync_plex=True,
        online_lookup=True,
    )
    return replace(base, **changes)


def shared(name: str = "Compilations", *, albums: int = 4, by_hand: bool = False) -> FolderReview:
    folder = MUSIC / name
    image = cover(folder, "Folder.jpg", 900, look=5, kind="file")
    base = review(name)
    facts = {
        **base.facts,
        "folder": str(folder),
        "classification": "mixed_album",
        "album_count": albums,
        "manual_lane": by_hand,
        "eligible_for_quarantine": not by_hand,
        "art_files": [{"name": "Folder.jpg"}],
        "albums": [
            {"album": f"Harbour Sampler {index + 1}", "album_artist": "Various Artists"}
            for index in range(albums)
        ],
        "albums_without_embedded_cover": 1,
    }
    samples = tuple(cover(folder, f"own{index}", 500, look=index + 6) for index in range(4))
    return replace(
        base,
        folder=folder,
        facts=facts,
        now=image,
        candidates=(),
        counts=(),
        poster_samples=samples,
    )


def library() -> list[FolderReview]:
    """One folder or more for every chip."""

    mixed = review("Orchid Avenue", "Hollow Pines", look=4)
    other = cover(mixed.folder, "other", 500, look=9)
    small = mixed.counts[0][0]
    current = review("Night Ferry", now=1200)
    return [
        review("Paper Moons", look=1),
        review("Glass Orchard", look=2),
        review("Low Tide Radio", "The Ferry Lights", look=3),
        replace(mixed, counts=((small, 6), (other, 5)), candidates=(*mixed.candidates, other)),
        review("Harbour Lights", now=0, look=8),
        review("Brass and Salt", now=300, new=450, look=7),
        shared(),
        replace(
            current,
            decision="current",
            now_matches_all=True,
            candidates=current.counts[0][:1],
        ),
        replace(review("Attic Tapes"), too_many_tracks=True),
    ]


class Library:
    """Answers the operations of the tool from made-up reviews and records what was asked."""

    writes_via_server = False

    def __init__(self, reviews: Sequence[FolderReview]) -> None:
        self.reviews = {str(item.folder): item for item in reviews}
        self.calls: list[tuple[str, Any]] = []
        self.plans: dict[str, dict[str, Any]] = {}
        self.hold: threading.Event | None = None
        # How many plans the service can keep at the same time.
        self.kept_plans = 1_000
        self.settings = SETTINGS
        self.picture_bytes = 1_000
        # How a write ends, and how many of its albums it finished (None: all of them).
        self.ends: tuple[str, int | None] = ("completed", None)
        self.posters: dict[str, Any] = {"updated": 1}
        # By album: the tracks whose cover is another one now, or why it can't be read or planned.
        self.changed: dict[str, int | Exception] = {}
        self.refused: dict[str, Exception] = {}
        self.lost_undo: set[str] = set()
        self.undo_fails: dict[str, Exception] = {}
        self.before: dict[str, FolderReview] = {}
        # What the folders say when they are listed again after a write.
        self.unlisted = ""
        self.operation_runs = type("Runs", (), {"background": False})()

    def called(self, name: str) -> list[Any]:
        return [value for call, value in self.calls if call == name]

    def _settings(self) -> UserSettings:
        return self.settings

    @property
    def session_factory(self) -> object:
        return self

    def audit_folder_art(self, **asked: Any) -> dict[str, Any]:
        self.calls.append(("list", asked))
        listed = list(self.reviews.values())
        for done in range(0, len(listed), 50):
            asked["progress"](done, None, "")
        return {
            "mode": "roots",
            "scope": [str(MUSIC)],
            "items": [dict(item.facts) for item in listed],
            "total": len(listed),
        }

    def read(self, _session: object, item: Mapping[str, Any], _settings: Any) -> FolderReview:
        if self.hold is not None and len(self.called("read")) >= 4:
            assert self.hold.wait(20)
        self.calls.append(("read", item["folder"]))
        return self.reviews[str(item["folder"])]

    def preview_cover_only(self, source: Path, **choice: Any) -> dict[str, Any]:
        plan = f"plan-{len(self.called('plan'))}"
        if getattr(self, "repeatable", False):
            plan = f"plan-{source.parent.name}"
        self.calls.append(("plan", {"source": source, **choice}))
        if (reason := self.refused.get(source.parent.name)) is not None:
            raise reason
        paths = [str(path) for path in choice.get("paths", (source,))]
        self.plans[plan] = {"paths": paths}
        while len(self.plans) > self.kept_plans:
            del self.plans[next(iter(self.plans))]
        return {
            "confirmation_id": plan,
            "cohort_paths": paths,
            "embedded_width": 1200,
            "embedded_height": 1200,
            "companion_images": [
                {"path": str(path.parent / "Folder.jpg"), "width": 1200, "height": 1200}
                for path in choice.get("companion_copy_paths", ())
            ],
            "backup_retained": self.keeps(source.parent),
            "byte_count": self.picture_bytes,
        }

    def keeps(self, folder: Path) -> bool:
        kept = self.settings.backup_strategy == "full_file"
        return kept and folder.name not in self.lost_undo

    def still_shown(self, item: FolderReview) -> tuple[Path, ...]:
        changed = self.changed.get(item.title, 0)
        if isinstance(changed, Exception):
            raise changed
        return item.paths[:changed]

    def held_artwork_plan_image(self, plan: str) -> object | None:
        return self.plans.get(plan)

    def derived_writes_allowed(self) -> bool:
        return True

    def execute_cover_only_batch(self, albums: list[dict[str, str]], **more: Any) -> dict[str, Any]:
        self.calls.append(("write", {"albums": albums, **more}))
        status, finished = self.ends
        albums = albums[:finished]
        receipts = [
            {
                "source_path": path,
                "operation_id": f"op-{album['confirmation_id']}-{index}",
                "backup_retained": self.keeps(Path(path).parent),
            }
            for album in albums
            for index, path in enumerate(self.plans[album["confirmation_id"]]["paths"])
        ]
        for album in albums:
            folder = str(Path(album["path"]).parent)
            before = self.before[folder] = self.reviews[folder]
            self.reviews[folder] = replace(
                before,
                now=before.candidates[0],
                counts=((before.candidates[0], len(before.paths)),),
                now_matches_all=True,
                decision="current",
            )
        return {
            "run_id": "run-1",
            "status": status,
            "result": {
                "receipts": receipts,
                "completed_count": len(receipts),
                "plex_posters": self.posters,
            },
        }

    def cancel_operation_run(self, run: str) -> None:
        self.calls.append(("cancel", run))

    def undo_artwork(self, operation_id: str) -> None:
        self.calls.append(("undo", operation_id))
        if (reason := self.undo_fails.get(operation_id)) is not None:
            raise reason
        source = self.plans[operation_id.split("-", 1)[1].rsplit("-", 1)[0]]["paths"][0]
        folder = str(Path(source).parent)
        self.reviews[folder] = self.before[folder]


class Auditor:
    """Lists a folder again after a write (``FolderArtAuditService``)."""

    reviews: Mapping[str, FolderReview] = {}

    def __init__(self, session: Library, **_options: Any) -> None:
        self.library = session

    def list_folder(self, folder: Path) -> Any:
        self.library.calls.append(("list_again", str(folder)))
        error = self.library.unlisted or None
        return type("Listing", (), {"error": error, "audio_files": (1,), "folder": folder})()

    def analyze(self, listing: Any) -> Any:
        facts = dict(self.library.reviews[str(listing.folder)].facts)
        return type("Audit", (), {"document": lambda _self: facts})()


@pytest.fixture
def make(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Any]]:
    """Open the page over a made-up library: ``make(reviews, ...)`` gives (page, library)."""

    libraries: list[Library] = []

    def build(session: Library, item: Mapping[str, Any], settings: Any) -> FolderReview:
        found = session.read(session, item, settings)
        return replace(
            found,
            keeps_backup=settings.backup_strategy == "full_file",
            plex_enabled=settings.plex_enabled,
            sync_plex=settings.plex_enabled and settings.plex_sync_mode == "automatic",
        )

    monkeypatch.setattr(tool_adapters_folder_art, "build_folder_review", build)
    monkeypatch.setattr(
        tool_adapters_folder_art, "changed_tracks", lambda item: libraries[-1].still_shown(item)
    )
    monkeypatch.setattr(tool_adapters_folder_art, "FolderArtAuditService", Auditor)
    monkeypatch.setattr(FolderArtworkTool, "_recent_quarantine", lambda *_args: None)
    monkeypatch.setattr(FolderArtworkTool, "coverage", staticmethod(lambda *_args: ""))

    def opened(
        reviews: Sequence[FolderReview],
        *,
        check: bool = True,
        tool: FolderArtworkTool | None = None,
        **options: Any,
    ) -> tuple[ToolRunPage, Library]:
        service = Library(reviews)
        libraries.append(service)
        page, _specs = open_page(qtbot, service, tool or FolderArtworkTool(), **options)
        page.activateWindow()
        if check:
            page.audit()
            idle(qtbot, page, lambda: len(page.rows) == len(service.reviews))
        return page, service

    yield opened
    for service in libraries:
        if service.hold is not None:
            service.hold.set()


def drawer(page: ToolRunPage) -> FolderArtworkPanel:
    panel = page.picture_panel
    assert isinstance(panel, FolderArtworkPanel)
    return panel


def counts(page: ToolRunPage) -> dict[str, str]:
    view = page._view
    assert view is not None
    buttons = view.chips["state"].buttons.items()
    return {value: button.text() for value, button in buttons if value != NAMED}


def show(page: ToolRunPage, lane: str) -> list[str]:
    """Choose a chip; the albums on the cards."""

    page.set_filter_values({"state": lane})
    model = drawer(page).sheet.model
    return [str(model.index(row).data()) for row in range(model.rowCount())]


def chosen(page: ToolRunPage) -> list[str]:
    return [row.payload.title for row in page.checked_rows()]


def choose(page: ToolRunPage, album: str) -> None:
    row = next(row for row in page.rows if row.payload.title == album)
    page.set_filter_values({"state": row.payload.lane})
    assert page.select_key(row.key)


# The check and its chips --------------------------------------------------------------------


def test_every_folder_stands_in_one_chip_and_nothing_is_chosen(make: Any) -> None:
    page, service = make(library())
    assert on_new_page(page.adapter)
    assert page.current_step() == PAGE_REVIEW
    words = counts(page)
    assert [text.rsplit(maxsplit=1)[-1] for text in words.values()] == [
        *("3", "3", "0", "0", "0", "1", "1", "1")
    ]
    # The shared image can be moved, so it is found; the folder with too many tracks is not checked.
    assert page.headline_label.text() == "7 folders to look at · 1 not checked"
    assert "8 folders checked" in page.note_label.text()
    assert show(page, "waiting") == ["Orchid Avenue", "Harbour Lights", "Brass and Salt"]
    assert show(page, "clear") == ["Paper Moons", "Glass Orchard", "Low Tide Radio"]
    assert show(page, "shared") == ["Compilations"]
    assert show(page, "current") == ["Night Ferry"]
    assert show(page, "left_out") == ["Attic Tapes"]
    assert not chosen(page) and not page.apply_button.isEnabled()
    assert not service.called("plan") and not service.called("write")


def test_a_chosen_folder_lists_all_that_is_in_it(qtbot: Any, make: Any, tmp_path: Path) -> None:
    """0.9.10: also what is up to date. A folder that isn't there is said to be missing."""

    page, service = make(library(), check=False)
    page.set_filter_values({"folder": str(tmp_path)})
    page.audit()
    idle(qtbot, page, lambda: len(page.rows) == len(service.reviews))
    view = page._view
    assert view is not None
    assert view.chips["state"].value() == NAMED
    assert view.chips["state"].count(NAMED) == len(service.reviews)
    assert len(show(page, NAMED)) == len(service.reviews)

    listed = len(service.called("list"))
    page.set_filter_values({"folder": str(tmp_path / "nope")})
    page.audit()
    idle(qtbot, page, lambda: "nope isn't there." in view.shell.outcome.message_label.text())
    assert len(service.called("list")) == listed


def test_the_scope_says_what_a_check_reads(qtbot: Any, tmp_path: Path) -> None:
    from contextlib import closing

    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    tool = FolderArtworkTool()
    assert tool.scope_text({"folder": "", "recursive": True}) == "All library folders"
    assert tool.scope_text({"folder": "D:/Music", "recursive": True}) == "D:/Music, with subfolders"
    assert tool.scope_text({"folder": "D:/Music", "recursive": False}) == "Only D:/Music"
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        page, _specs = open_page(qtbot, service, tool)
        view = page._view
        assert view is not None
        qtbot.waitUntil(lambda: "Choose a folder first" in view.coverage.text())
        page.set_filter_values({"folder": str(tmp_path)})
        qtbot.waitUntil(lambda: "every folder below it" in view.coverage.text())
        assert not page.busy


def test_a_check_that_stopped_goes_on_with_the_next_folder(qtbot: Any, make: Any) -> None:
    reviews = [review(f"Paper Moons {index}", look=index % 9 + 1) for index in range(60)]
    page, service = make(reviews, check=False)
    service.hold = threading.Event()
    page.audit()
    qtbot.waitUntil(lambda: len(service.called("read")) >= 4)
    page.pause_button.click()
    service.hold.set()
    idle(qtbot, page, page.continue_button.isVisible)
    first = len(page.rows)
    assert 4 <= first < 60
    drawer(page).use.click()
    assert len(chosen(page)) == 1
    page.continue_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 60)
    # No folder is read twice or left out, and the decision stays.
    assert sorted(service.called("read")) == sorted(str(item.folder) for item in reviews)
    assert len(service.called("list")) == 1
    assert len(chosen(page)) == 1
    assert page.headline_label.text() == "60 folders to look at"


def test_a_check_can_be_cancelled_while_it_lists_the_folders(qtbot: Any, make: Any) -> None:
    page, service = make([review(f"Paper Moons {index}") for index in range(200)], check=False)
    listing, go_on = threading.Event(), threading.Event()
    listed = service.audit_folder_art

    def slow(**asked: Any) -> Any:
        listing.set()
        assert go_on.wait(20)
        return listed(**asked)

    service.audit_folder_art = slow
    page.audit()
    qtbot.waitUntil(listing.is_set)
    page.pause_button.click()
    go_on.set()
    idle(qtbot, page)
    assert not page.rows and not service.called("read")


# The cards and the drawer ---------------------------------------------------------------------


def test_a_card_shows_both_sizes_the_state_and_speaks_them(make: Any) -> None:
    page, _service = make(library())
    show(page, "clear")
    model = drawer(page).sheet.model
    spoken = model.index(0).data(Qt.ItemDataRole.AccessibleTextRole)
    assert spoken == "Paper Moons, Mara Quill. 300 → 1,200 px. To decide."
    show(page, "shared")
    assert (
        model.index(0)
        .data(Qt.ItemDataRole.AccessibleTextRole)
        .startswith("Compilations. 4 albums. Shared")
    )


def test_the_drawer_compares_and_says_why(make: Any) -> None:
    page, _service = make(library())
    panel = drawer(page)
    choose(page, "Paper Moons")
    assert panel.heading.text() == "Paper Moons" and panel.tracks.text() == "11 tracks"
    # The start of the path is the same for every folder: it is on hover (0.9.10).
    assert panel.path.full_text() == str(Path("Mara Quill") / "Paper Moons")
    assert panel.path.toolTip() == str(MUSIC / "Mara Quill" / "Paper Moons")
    assert "in the tracks" in panel.now_words.text() and "300" in panel.now_words.text()
    assert "Folder.jpg" in panel.proposed_words.text() and "1,200" in panel.proposed_words.text()
    assert "under your preferred 600 px" in panel.reason.text()
    assert "Cover in up to 11 tracks" in panel.effects.text()
    choose(page, "Attic Tapes")
    assert "more than 256 tracks" in panel.reason.text()
    for button in (panel.use, panel.keep, panel.skip, panel.others):
        assert not button.isVisible()


def test_a_shared_folder_offers_its_two_repairs_or_says_why_not(
    make: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, _service = make([shared(albums=9), shared("Kept by hand", by_hand=True)])
    panel = drawer(page)
    asked: list[str] = []
    monkeypatch.setattr(page, "run_action", asked.append)
    assert "Compilations holds 9 albums" in panel.reason.text()
    assert panel.albums.text().count("\n") == 5 and panel.all_albums.isVisible()
    assert panel.repair.property("kind") == "write"
    assert panel.quarantine.property("kind") == "danger"
    panel.repair.click()
    panel.quarantine.click()
    assert asked == [REPAIR, "quarantine"]
    assert not panel.use.isVisible() and not panel.keep.isVisible()
    choose(page, "Kept by hand")
    assert "manage it by hand" in panel.reason.text()
    assert not panel.repair.isVisible() and not panel.quarantine.isVisible()


# Decisions ----------------------------------------------------------------------------------


def test_the_keys_decide_and_the_next_folder_follows(qtbot: Any, make: Any) -> None:
    reviews = [
        replace(item, counts=()) for item in (review(f"Paper Moons {index}") for index in range(6))
    ]
    page, _service = make(reviews)
    panel = drawer(page)
    view = panel.sheet.view
    view.setFocus()
    assert panel.heading.text() == "Paper Moons 0"
    qtbot.keyClick(view, Qt.Key.Key_A)
    assert chosen(page) == ["Paper Moons 0"] and panel.heading.text() == "Paper Moons 1"
    qtbot.keyClick(view, Qt.Key.Key_J)
    assert panel.heading.text() == "Paper Moons 2"
    qtbot.keyClick(view, Qt.Key.Key_N)
    qtbot.keyClick(view, Qt.Key.Key_S)
    assert panel.heading.text() == "Paper Moons 4"
    qtbot.keyClick(view, Qt.Key.Key_K)
    assert panel.heading.text() == "Paper Moons 1"
    qtbot.keyClick(view, Qt.Key.Key_Right)
    assert panel.heading.text() == "Paper Moons 4"
    assert show(page, "kept") == ["Paper Moons 2"] and show(page, "skipped") == ["Paper Moons 3"]
    qtbot.keyClick(view, Qt.Key.Key_U)
    assert show(page, "skipped") == []
    assert len(show(page, "waiting")) == 4
    assert [text.rsplit(maxsplit=1)[-1] for text in counts(page).values()][:5] == [
        *("4", "0", "1", "1", "0")
    ]
    assert view.hasFocus() or panel.sheet.isAncestorOf(page.focusWidget())


def test_key_a_says_why_a_small_cover_is_not_used_and_one_click_accepts_it(
    qtbot: Any, make: Any
) -> None:
    page, service = make(library())
    panel = drawer(page)
    choose(page, "Brass and Salt")
    assert panel.reason.text() == (
        "The best cover found is 450 px, under your 600 px. Use it anyway, or keep looking."
    )
    assert not panel.use.isVisible() and panel.use_small.text() == "Use 450 px"
    panel.sheet.view.setFocus()
    qtbot.keyClick(panel.sheet.view, Qt.Key.Key_A)
    assert not chosen(page)
    panel.use_small.click()
    assert chosen(page) == ["Brass and Salt"]
    apply(qtbot, page)
    assert service.called("plan")[0]["allow_small"] is True


def test_the_clear_upgrades_are_chosen_with_one_decision(make: Any) -> None:
    page, _service = make(library())
    panel = drawer(page)
    assert not panel.sheet.banner.isVisible()
    show(page, "clear")
    assert panel.sheet.banner_title.text() == "3 folders get the same picture, larger."
    assert panel.sheet.choose_clear.text() == "Use the new cover for all 3 folders"
    panel.sheet.choose_clear.click()
    assert chosen(page) == ["Paper Moons", "Glass Orchard", "Low Tide Radio"]
    assert page.filter_value("state") == "approved" and not panel.sheet.banner.isVisible()
    assert page.apply_button.text() == "Write covers to 33 tracks…"
    # The mixed folder and the one without a cover still wait: they are never a clear upgrade.
    assert show(page, "waiting") == ["Orchid Avenue", "Harbour Lights", "Brass and Salt"]


def test_taking_the_ticks_back_makes_the_folders_wait_again(make: Any) -> None:
    page, _service = make(library())
    show(page, "clear")
    drawer(page).sheet.choose_clear.click()
    view = page._view
    assert view is not None
    view.shell.bar.all_button.click()
    assert not chosen(page) and not page.apply_button.isEnabled()
    assert len(show(page, "clear")) == 3
    # Chosen again, a folder is ticked again.
    drawer(page).use.click()
    assert chosen(page) == ["Paper Moons"]


def test_another_picture_keeps_the_folder_in_view(
    make: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, _service = make(library())
    panel = drawer(page)
    choose(page, "Orchid Avenue")
    panel.use.click()
    choose(page, "Orchid Avenue")
    monkeypatch.setattr(panel, "_ask", lambda *_args: True)
    panel._pick(2)
    assert page.filter_value("state") == "waiting"
    assert panel.heading.text() == "Orchid Avenue" and "500" in panel.proposed_words.text()
    assert not chosen(page)


def test_copying_to_the_albums_other_folders_says_why_it_is_off(make: Any) -> None:
    one, disc = review("Paper Moons"), MUSIC / "Mara Quill" / "Paper Moons" / "Disc 2"
    two = replace(one, folder=disc, facts={**one.facts, "folder": str(disc)})
    page, _service = make([one, two])
    panel = drawer(page)
    panel.refresh_menu()
    assert panel.include_siblings.isVisible() and not panel.include_siblings.isEnabled()
    assert "Copy shared album images" in panel.include_siblings.toolTip()
    page, _service = make([replace(item, copy_shared_images=True) for item in (one, two)])
    panel = drawer(page)
    panel.refresh_menu()
    assert "no new album image" in panel.include_siblings.toolTip()
    page, _service = make([replace(item, copy_shared_images=True, cap=900) for item in (one, two)])
    panel = drawer(page)
    panel.refresh_menu()
    assert panel.include_siblings.isEnabled()
    assert panel.include_siblings.text() == "Copy to 1 other folder of this album…"


# Searches -------------------------------------------------------------------------------------


def _search(
    monkeypatch: pytest.MonkeyPatch, found: Callable[[FolderReview], tuple[FolderPicture, ...]]
) -> threading.Event:
    go_on = threading.Event()

    def look(_service: Any, asked: FolderReview, *, stand_in: bool) -> tuple[FolderPicture, ...]:
        assert go_on.wait(20)
        return found(asked)

    monkeypatch.setattr(folder_art_panel, "find_album_images", look)
    return go_on


def test_stop_ends_a_search_at_once_and_its_answer_is_ignored(
    qtbot: Any, make: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    go_on = _search(monkeypatch, lambda asked: (cover(asked.folder, "found", 2000, look=6),))
    page, _service = make(library())
    panel = drawer(page)
    choose(page, "Paper Moons")
    before = panel._review
    panel.find_original.trigger()
    qtbot.waitUntil(panel.stop.isVisible)
    assert not panel.others.isEnabled()
    panel.stop.click()
    assert not panel.stop.isVisible() and panel.others.isEnabled()
    assert "stopped" in panel.reason.text()
    go_on.set()
    qtbot.wait(100)
    assert panel._review is before


def test_a_search_that_ends_later_fills_its_own_folder(
    qtbot: Any, make: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    go_on = _search(monkeypatch, lambda asked: (cover(asked.folder, "found", 2000, look=6),))
    page, _service = make(library())
    panel = drawer(page)
    choose(page, "Paper Moons")
    panel.find_original.trigger()
    choose(page, "Glass Orchard")
    go_on.set()
    qtbot.waitUntil(lambda: "New pictures were found for Paper Moons" in panel.reason.text())
    assert panel.heading.text() == "Glass Orchard"
    choose(page, "Paper Moons")
    assert "2,000" in panel.proposed_words.text() and not chosen(page)


# Writing ---------------------------------------------------------------------------------------


def test_apply_writes_only_the_chosen_folders_and_undo_brings_them_back(
    qtbot: Any, make: Any
) -> None:
    page, service = make(library())
    choose(page, "Paper Moons")
    drawer(page).use.click()
    choose(page, "Glass Orchard")
    drawer(page).keep.click()
    assert page.apply_button.text() == "Write covers to 11 tracks…"
    # The chip shows other folders now. The chosen one stands in Chosen: no filter hides it.
    why = page._view.shell.bar.why_label
    assert "not in the list" not in why.text()
    show(page, "clear")
    assert "not in the list" not in why.text()
    apply(qtbot, page)
    plans = service.called("plan")
    assert [plan["source"].parent.name for plan in plans] == ["Paper Moons"]
    assert len(plans[0]["paths"]) == 11 and plans[0]["preserve_capped_original"] is True
    written = service.called("write")[0]
    assert len(written["albums"]) == 1 and written["synchronize_plex"] is False
    assert "Wrote covers to 11 tracks in 1 folder." in page.message_label.text()
    assert page.current_step() == PAGE_DONE and page.undo_button.isEnabled()
    # Only the written folder was read again, and the other decision is still there.
    assert len(service.called("list")) == 1
    assert service.called("list_again") == [str(MUSIC / "Mara Quill" / "Paper Moons")]
    assert len(service.called("read")) == len(service.reviews) + 1
    assert show(page, "kept") == ["Glass Orchard"] and not chosen(page)
    assert "Paper Moons" in show(page, "current")
    page.undo()
    idle(qtbot, page, lambda: not page.undo_button.isEnabled())
    assert len(service.called("undo")) == 11
    # The Undo reads that one folder again, too. It waits for a new decision, without a tick.
    assert service.called("list_again") == [str(MUSIC / "Mara Quill" / "Paper Moons")] * 2
    assert len(service.called("list")) == 1 and not page.out_of_date()
    assert "Paper Moons" in show(page, "clear") and not chosen(page)
    assert show(page, "kept") == ["Glass Orchard"]


# After Apply and Undo ----------------------------------------------------------------------------


def _write_one(qtbot: Any, page: ToolRunPage, album: str = "Paper Moons") -> str:
    choose(page, album)
    drawer(page).use.click()
    key = page.checked_rows()[0].key
    apply(qtbot, page)
    return key


def _row(page: ToolRunPage, key: str) -> Any:
    return next((row for row in page.rows if row.key == key), None)


def test_the_folders_that_got_a_copy_are_read_again_too(qtbot: Any, make: Any) -> None:
    one, two = review("Paper Moons"), review("Paper Moons II", look=2)
    page, service = make([one, two, review("Low Tide Radio", look=3)])
    choose(page, "Paper Moons")
    panel = drawer(page)
    chosen_one = replace(page._selected_row().payload, sibling_paths=(two.paths[0],))
    panel._replace({str(one.folder): chosen_one})
    panel.use.click()
    apply(qtbot, page)
    assert sorted(service.called("list_again")) == sorted((str(one.folder), str(two.folder)))
    assert len(page.rows) == 3 and len(service.called("read")) == 5


def test_a_folder_that_was_not_checked_after_the_write_takes_no_decision(
    qtbot: Any, make: Any
) -> None:
    """The check of the written folders was cancelled. The one that was left out may have
    changed, so nothing can be chosen for it before the next check."""

    page, service = make(library())
    _choose_two(page)
    service.changed["Glass Orchard"] = 2
    service.hold = threading.Event()
    page.apply_button.click()
    qtbot.waitUntil(lambda: page._runner.phase == "recheck", timeout=20_000)
    page.cancel_button.click()
    service.hold.set()
    idle(qtbot, page)
    assert _row(page, str(MUSIC / "Mara Quill" / "Paper Moons")) is None  # it is done
    left = _row(page, str(MUSIC / "Mara Quill" / "Glass Orchard"))
    assert left.left_out and not chosen(page)
    assert "Glass Orchard" in show(page, "left_out")
    assert page.select_key(left.key)
    panel = drawer(page)
    assert panel.reason.text().startswith("This folder was not checked again after the last write")
    assert not panel._choice.isVisibleTo(page)
    panel._decide("approved")
    panel._replace({left.key: replace(panel._review, decision="approved")})
    assert not chosen(page) and "Glass Orchard" in show(page, "left_out")
    # The next check reads it, and the person decides again: its covers are other ones now.
    service.reviews[left.key] = replace(service.reviews[left.key], seen=("other",) * 11)
    page.audit()
    idle(qtbot, page)
    assert not chosen(page) and "Glass Orchard" in show(page, "clear")


def test_a_folder_that_can_not_be_read_after_the_write_is_not_called_done(
    qtbot: Any, make: Any
) -> None:
    page, service = make(library())
    _choose_two(page)
    service.changed["Glass Orchard"] = 2
    service.unlisted = "The network path was not found."
    apply(qtbot, page)
    left = _row(page, str(MUSIC / "Mara Quill" / "Glass Orchard"))
    assert left is not None and left.left_out
    assert "The network path was not found." in page.log.toPlainText()
    service.unlisted = ""
    page.audit()
    idle(qtbot, page)
    assert not _row(page, left.key).left_out


def test_an_undo_that_could_not_check_again_asks_for_a_new_decision(qtbot: Any, make: Any) -> None:
    tool = FolderArtworkTool()
    page, service = make(library(), tool=tool)
    key = _write_one(qtbot, page)
    service.unlisted = "The network path was not found."
    page.undo()
    idle(qtbot, page, lambda: not page.undo_button.isEnabled())
    qtbot.waitUntil(lambda: not chosen(page), timeout=5_000)
    assert _row(page, key).payload.decision == "waiting" and not tool.decided(key)
    assert not page.apply_button.isEnabled() and "Paper Moons" in show(page, "clear")
    choose(page, "Paper Moons")
    drawer(page).use.click()
    assert page.apply_button.text() == "Write covers to 11 tracks…" and tool.decided(key)


def test_a_decision_on_other_covers_does_not_come_back(qtbot: Any, make: Any) -> None:
    """The same picture in Folder.jpg, but the tracks got another cover since the decision."""

    page, service = make(library())
    choose(page, "Paper Moons")
    drawer(page).use.click()
    key = page.checked_rows()[0].key
    service.reviews[key] = replace(service.reviews[key], seen=("other",) * 11)
    page.audit()
    idle(qtbot, page, lambda: len(service.called("list")) == 2)
    assert not chosen(page) and "Paper Moons" in show(page, "clear")


def test_another_folder_in_scope_puts_the_results_out_of_date(qtbot: Any, make: Any) -> None:
    page, _service = make(library())
    choose(page, "Paper Moons")
    drawer(page).use.click()
    assert page.apply_button.isEnabled() and not page.out_of_date()
    page.set_filter_values({"folder": str(MUSIC / "Mara Quill")})
    assert page.out_of_date() and not page.apply_button.isEnabled()
    page.set_filter_values({"folder": ""})
    assert not page.out_of_date() and page.apply_button.isEnabled()
    # What is written beside the covers belongs to the choice, not to the scope.
    drawer(page).boxes["plex"].click()
    assert not page.out_of_date() and page.apply_button.isEnabled()


def test_a_declined_question_writes_nothing_and_keeps_the_choice(qtbot: Any, make: Any) -> None:
    page, service = make(library(), confirm=lambda _spec: False)
    choose(page, "Paper Moons")
    drawer(page).use.click()
    apply(qtbot, page)
    assert service.called("plan") and not service.called("write")
    assert chosen(page) == ["Paper Moons"] and page.apply_button.isEnabled()


def test_one_apply_and_one_undo_span_several_cover_runs(qtbot: Any, make: Any) -> None:
    asked: list[Any] = []
    page, service = make(
        [review(f"Paper Moons {index}", tracks=200, look=1) for index in range(5)],
        confirm=lambda spec: not asked.append(spec),
    )
    service.repeatable = True
    drawer(page).sheet.choose_clear.click()
    assert page.apply_button.text() == "Write covers to 1,000 tracks…"
    apply(qtbot, page)
    writes = service.called("write")
    assert len(asked) == 1
    assert [len(write["albums"]) for write in writes] == [2, 2, 1]
    assert len({write["selection_id"] for write in writes}) == 1
    assert not chosen(page)
    page.undo()
    idle(qtbot, page, lambda: not page.undo_button.isEnabled())
    assert len(service.called("undo")) == 1000


def test_automatic_sync_does_not_choose_a_poster_that_undo_cannot_restore(
    qtbot: Any, make: Any
) -> None:
    page, service = make(library())
    panel = drawer(page)
    folder_image, plex = panel.boxes["folder_original"], panel.boxes["plex"]
    assert panel.isAncestorOf(folder_image) and folder_image.isChecked() and not plex.isChecked()
    choose(page, "Paper Moons")
    folder_image.click()
    panel.use.click()
    apply(qtbot, page)
    assert service.called("plan")[0]["preserve_capped_original"] is False
    assert service.called("write")[0]["synchronize_plex"] is False


def test_decisions_last_for_the_same_folder_and_picture(qtbot: Any, make: Any) -> None:
    tool = FolderArtworkTool()
    page, service = make(library(), tool=tool)
    choose(page, "Paper Moons")
    drawer(page).use.click()
    choose(page, "Glass Orchard")
    drawer(page).skip.click()
    key = str(MUSIC / "Mara Quill" / "Paper Moons")
    service.reviews[key] = review("Paper Moons", new=1500, look=9)
    page.audit()
    idle(qtbot, page, lambda: len(service.called("list")) == 2)
    # Another picture stands in Folder.jpg now: that folder waits for a new decision.
    assert not chosen(page) and show(page, "skipped") == ["Glass Orchard"]


def test_a_window_that_only_reads_asks_before_it_writes(qtbot: Any, make: Any) -> None:
    page, service = make(library())
    page.adapter.write_blocker = lambda _paths: ReadOnlyReason("The server writes.", "write covers")
    choose(page, "Paper Moons")
    drawer(page).use.click()
    assert chosen(page) == ["Paper Moons"]
    page.apply_button.click()
    idle(qtbot, page)
    assert not service.called("write")
    assert chosen(page) == ["Paper Moons"]


def test_a_server_writes_the_folder_images_but_not_a_cover_from_a_track(
    qtbot: Any, make: Any
) -> None:
    page, service = make(library())
    service.writes_via_server = True
    choose(page, "Orchid Avenue")
    drawer(page)._pick(2)
    drawer(page).use_small.click()
    apply(qtbot, page)
    assert not service.called("plan") and "server" in page.message_label.text()


# What the person saw is what is written ----------------------------------------------------------


def _choose_two(page: ToolRunPage) -> None:
    for album in ("Paper Moons", "Glass Orchard"):
        choose(page, album)
        drawer(page).use.click()


def test_a_cover_that_changed_since_the_check_is_left_out_with_the_reason(
    qtbot: Any, make: Any
) -> None:
    asked: list[Any] = []
    page, service = make(library(), confirm=lambda spec: not asked.append(spec))
    _choose_two(page)
    service.changed["Paper Moons"] = 3
    apply(qtbot, page)
    assert [Path(plan["path"]).parent.name for plan in service.called("write")[0]["albums"]] == [
        "Glass Orchard"
    ]
    left_out = (
        "1 chosen folder is left out:",
        "Paper Moons: the covers of 3 tracks are not the ones the check showed.",
    )
    assert set(left_out) <= set(asked[0].problems)
    assert set(left_out) <= set(page.log.toPlainText().splitlines())  # and it stays in the steps
    # It comes back without its tick, waiting for a new decision, and it says why.
    assert not chosen(page) and "Paper Moons" in show(page, "clear")
    choose(page, "Paper Moons")
    assert drawer(page).reason.text().startswith(left_out[1])
    # A file that can't be read now is not called changed, and with nothing left there is no
    # question: the page says why.
    service.changed["Paper Moons"] = OSError("The network name is no longer available.")
    choose(page, "Paper Moons")
    drawer(page).use.click()
    page.apply_button.click()
    idle(qtbot, page)
    assert len(asked) == 1 and len(service.called("write")) == 1
    said = page.message_label.text()
    assert "Paper Moons: a track can't be read now. Check again to see it" in said
    assert "are not the ones" not in said


def test_one_refused_folder_leaves_the_others_and_a_silent_server_leaves_all(
    qtbot: Any, make: Any
) -> None:
    asked: list[Any] = []
    page, service = make(library(), confirm=lambda spec: not asked.append(spec))
    _choose_two(page)
    service.refused["Paper Moons"] = DesktopServerRefused("The picture is too small.", status=400)
    apply(qtbot, page)
    assert "Paper Moons: The picture is too small." in asked[0].problems
    assert len(service.called("write")[0]["albums"]) == 1
    service.refused["Paper Moons"] = DesktopServerDisconnected("The server did not answer.")
    choose(page, "Low Tide Radio")
    drawer(page).use.click()
    choose(page, "Paper Moons")
    drawer(page).use.click()
    page.apply_button.click()
    idle(qtbot, page)
    assert len(asked) == 1 and len(service.called("write")) == 1
    said = page.message_label.text()
    assert "did not answer" in said and "left out" not in said
    assert "Paper Moons" in chosen(page)  # The choice waits for the server.


def test_without_backups_the_page_promises_no_undo_and_the_question_says_so(
    qtbot: Any, make: Any
) -> None:
    asked: list[Any] = []
    page, service = make(
        library(), check=False, confirm=lambda spec: not asked.append(spec) and False
    )
    header = page._view.shell.header
    assert header.touches.touches == ("files", "can_undo")
    service.settings = SETTINGS.model_copy(update={"backup_strategy": "database_history"})
    page.audit()
    idle(qtbot, page, lambda: len(page.rows) == len(service.reviews))
    assert header.touches.touches == ("files", "no_undo")
    drawer(page).boxes["plex"].click()
    assert header.touches.touches == ("files", "plex", "no_undo")
    assert not page.checked_rows()
    choose(page, "Paper Moons")
    assert "No Undo: Settings keep no backup of the old covers." in drawer(page).effects.text()
    drawer(page).use.click()
    apply(qtbot, page)
    assert asked[0].no_undo and not service.called("write")
    assert "Also updates 1 poster in Plex." in asked[0].problems  # and it promises no Undo


def test_a_choice_made_with_undo_is_not_kept_when_settings_stop_keeping_backups(
    qtbot: Any, make: Any
) -> None:
    page, service = make(library())
    _choose_two(page)
    # Settings changed while the page was open: the fresh plan has no Undo.
    service.lost_undo.add("Paper Moons")
    apply(qtbot, page)
    assert len(service.called("write")[0]["albums"]) == 1
    assert "Settings no longer keep the old covers" in page.log.toPlainText()
    assert not chosen(page)
    choose(page, "Paper Moons")
    drawer(page).use.click()
    service.settings = UserSettings(backup_strategy="database_history")
    page.audit()
    idle(qtbot, page, lambda: len(service.called("list")) == 2)
    assert not chosen(page)


def test_every_folder_that_can_not_be_undone_is_in_the_question(qtbot: Any, make: Any) -> None:
    asked: list[Any] = []
    page, service = make(
        [review(f"Paper Moons {index:03}", tracks=1) for index in range(240)],
        check=False,
        confirm=lambda spec: not asked.append(spec) and False,
    )
    service.settings = UserSettings(backup_strategy="database_history")
    page.audit()
    idle(qtbot, page, lambda: len(page.rows) == 240)
    drawer(page).sheet.choose_clear.click()
    apply(qtbot, page)
    assert asked[0].no_undo and len(asked[0].rows) == 240
    assert all("no Undo" in row.field for row in asked[0].rows)


def test_undo_goes_past_one_refused_track_and_stops_when_the_server_is_gone(
    qtbot: Any, make: Any
) -> None:
    page, service = make(library())
    choose(page, "Paper Moons")
    drawer(page).use.click()
    apply(qtbot, page)
    # The last track is undone first.
    service.undo_fails = {
        "op-plan-0-9": ValueError("10 Cinder.mp3 changed after the write."),
        "op-plan-0-4": DesktopServerDisconnected("The server did not answer."),
    }
    page.undo()
    idle(qtbot, page)
    assert len(service.called("undo")) == 7
    said = page.message_label.text()
    assert "5" in said and "did not answer" in said and "changed after the write" in said
    assert "05 Cinder.mp3: The server did not answer." in said  # each by the name of its song
    assert page.undo_button.isEnabled()
    service.undo_fails = {}
    page.undo()
    idle(qtbot, page, lambda: not page.undo_button.isEnabled())
    assert len(service.called("undo")) == 7 + 6


def test_continue_starts_over_when_the_list_changed(qtbot: Any, make: Any) -> None:
    reviews = [review(f"Paper Moons {index:02}", look=index % 9 + 1) for index in range(60)]
    page, service = make(reviews, check=False)
    service.hold = threading.Event()
    page.audit()
    qtbot.waitUntil(lambda: len(service.called("read")) >= 4)
    page.pause_button.click()
    service.hold.set()
    idle(qtbot, page, page.continue_button.isVisible)
    first = len(page.rows)
    # A write in between changed the first folder: it left the list the check walked.
    page.adapter._folders_changed([reviews[0].folder])
    service.reviews[str(reviews[0].folder)] = review("Paper Moons 00", now=1500, look=5)
    page.continue_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 60)
    assert len({row.key for row in page.rows}) == 60 and first < 60
    again = next(row for row in page.rows if row.payload.title == "Paper Moons 00")
    assert again.payload.now.fact[2] == 1500


def test_through_a_server_long_work_is_a_run_and_its_lists_are_read_again(
    qtbot: Any, make: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    dropped: list[Path] = []
    monkeypatch.setattr(
        "beatneat.automation.folder_art_operations.invalidate_folder_art_cache",
        lambda folders=None: dropped.extend(folders or ()),
    )
    big = ONE_REQUEST_TRACKS + 1
    page, service = make([review("Paper Moons", tracks=big), review("Glass Orchard"), shared()])
    service.writes_via_server = True
    asked: list[tuple[str, dict[str, Any]]] = []

    def preview_move(folders: list[Path], **more: Any) -> dict[str, Any]:
        asked.append(("move", more))
        name = {"name": "Folder.jpg", "folder": str(folders[0])}
        return {
            "folder_count": 1,
            "confirmation_id": "move-1",
            "members": [{**name, "path": str(folders[0] / "Folder.jpg")}],
            "recovery_paths": {
                str(folders[0] / "Folder.jpg"): str(MUSIC.parent / "Recovery" / "Folder.jpg")
            },
        }

    def move(_folders: list[Path], **_more: Any) -> dict[str, Any]:
        receipt = {
            "path": str(_folders[0] / "Folder.jpg"),
            "recovery_path": str(MUSIC.parent / "Recovery" / "Folder.jpg"),
        }
        return {
            "moved_count": 1,
            "batch_operation_id": "a" * 32,
            "operations": [{"folder": str(_folders[0]), "receipts": [receipt]}],
        }

    def back(_operation: str, **more: Any) -> dict[str, Any]:
        asked.append(("back", more))
        return {"restored_count": 1, "blocked_count": 0}

    service.preview_folder_art_quarantine = preview_move
    service.execute_folder_art_quarantine = move
    service.restore_folder_art = back
    _choose_two(page)
    apply(qtbot, page)
    assert ["progress" in plan for plan in service.called("plan")] == [True, False]
    assert {folder.name for folder in dropped} == {"Paper Moons", "Glass Orchard"}
    dropped.clear()
    choose(page, "Compilations")
    page.run_action(QUARANTINE)
    idle(qtbot, page, lambda: bool(dropped))
    assert [folder.name for folder in dropped] == ["Compilations"]
    dropped.clear()
    page.undo()
    idle(qtbot, page, lambda: not page.undo_button.isEnabled())
    assert [folder.name for folder in dropped] == ["Compilations"]
    assert [(name, "progress" in more) for name, more in asked] == [("move", True), ("back", True)]


# The posters in Plex ----------------------------------------------------------------------------


def test_the_question_names_the_posters_and_the_result_says_what_happened(
    qtbot: Any, make: Any
) -> None:
    asked: list[Any] = []
    page, service = make(library(), confirm=lambda spec: not asked.append(spec))
    header = page._view.shell.header
    assert not drawer(page).boxes["plex"].isChecked()
    assert header.touches.touches == ("files", "can_undo")
    drawer(page).boxes["plex"].click()
    assert header.touches.touches == ("files", "plex", "can_undo")
    _choose_two(page)
    service.posters = {"updated": 1, "open": 1, "reason": "Plex did not answer."}
    apply(qtbot, page)
    assert asked[0].problems == (
        "Also updates 2 posters in Plex. Undo brings back the covers in your songs and folders, "
        "not the Plex posters.",
    )
    said = page.message_label.text()
    assert "Updated 1 poster in Plex. 1 poster in Plex was not updated. Plex did not" in said
    page.undo()
    idle(qtbot, page, lambda: not page.undo_button.isEnabled())
    assert "The posters in Plex stay as they are." in page.message_label.text()


def test_with_updates_by_hand_the_poster_waits_for_the_box(qtbot: Any, make: Any) -> None:
    asked: list[Any] = []
    page, service = make(library(), check=False, confirm=lambda spec: not asked.append(spec))
    service.settings = SETTINGS.model_copy(update={"plex_sync_mode": "manual"})
    page.audit()
    idle(qtbot, page, lambda: len(page.rows) == len(service.reviews))
    choose(page, "Paper Moons")
    box = drawer(page).boxes["plex"]
    assert box.isVisibleTo(page) and not box.isChecked()
    assert page._view.shell.header.touches.touches == ("files", "can_undo")
    drawer(page).use.click()
    apply(qtbot, page)
    assert not asked[0].problems and service.called("write")[0]["synchronize_plex"] is False
    assert "Plex" not in page.message_label.text()
    page.undo()
    idle(qtbot, page, lambda: not page.undo_button.isEnabled())
    assert "Plex" not in page.message_label.text()


# Work that ends early, and work that does not fit ----------------------------------------------

_CANCELLED = {"cancelled": True, "status": "cancelled"}


def test_a_plan_cancelled_in_activity_says_so_and_keeps_the_choice(qtbot: Any, make: Any) -> None:
    page, service = make(library())
    choose(page, "Paper Moons")
    drawer(page).use.click()
    service.preview_cover_only = lambda *_args, **_more: dict(_CANCELLED)
    apply(qtbot, page)
    assert page.message_label.text() == "Cancelled. Nothing was changed."
    assert not service.called("write") and chosen(page) == ["Paper Moons"]
    service.preview_cover_only = lambda *_args, **_more: {
        "cancelled": True,
        "desktop_paused_run_id": "run-7",
    }
    page.apply_button.click()
    idle(qtbot, page)
    assert page.message_label.text() == "Paused in Activity. Continue or cancel it there."


@pytest.mark.parametrize("step", ["plan", "write", "undo"])
@pytest.mark.parametrize("action", [QUARANTINE, REPAIR])
def test_an_action_cancelled_in_activity_says_that_nothing_changed(
    qtbot: Any, make: Any, action: str, step: str
) -> None:
    page, service = make(library())
    folder = MUSIC / "Compilations"
    ended = dict(_CANCELLED)
    move = {"name": "Folder.jpg", "folder": str(folder), "path": str(folder / "Folder.jpg")}
    poster = {"album": "Paper Moons", "action": "refresh_album", "status": "refresh_album"}
    plans = {
        QUARANTINE: {
            "folder_count": 1,
            "confirmation_id": "c",
            "members": [move],
            "recovery_paths": {move["path"]: str(MUSIC.parent / "Recovery" / "Folder.jpg")},
        },
        REPAIR: {"upload_count": 0, "refresh_count": 1, "confirmation_id": "c", "albums": [poster]},
    }
    plan = ended if step == "plan" else plans[action]
    receipt = {**move, "recovery_path": str(MUSIC.parent / "Recovery" / "Folder.jpg")}
    done = (
        ended
        if step == "write"
        else {
            "moved_count": 1,
            "batch_operation_id": "a" * 32,
            "operations": [{"folder": str(folder), "receipts": [receipt]}],
        }
    )
    service.preview_folder_art_quarantine = lambda *_args, **_more: plan
    service.preview_plex_folder_art_repair = lambda *_args, **_more: plan
    service.execute_folder_art_quarantine = lambda *_args, **_more: done
    service.execute_plex_folder_art_repair = lambda *_args, **_more: ended
    service.restore_folder_art = lambda *_args, **_more: ended
    choose(page, "Compilations")
    page.run_action(action)
    idle(qtbot, page)
    if step == "undo" and action == QUARANTINE:
        page.undo()
        idle(qtbot, page)
        assert page.undo_button.isEnabled()  # nothing is back yet
    assert "Cancelled. Nothing was changed." in page.message_label.text()


@pytest.mark.parametrize("finished", [0, 1])
def test_a_write_cancelled_in_activity_keeps_only_what_it_never_reached(
    qtbot: Any, make: Any, finished: int
) -> None:
    page, service = make(library())
    _choose_two(page)
    first = service.reviews[page.checked_rows()[0].key].title
    service.ends = ("cancelled", finished)
    apply(qtbot, page)
    said = page.message_label.text()
    if finished:
        assert "Cancelled. Written so far: 11 covers." in said and len(chosen(page)) == 1
        assert first not in chosen(page)
    else:
        assert said.startswith("Cancelled. Nothing was changed.") and len(chosen(page)) == 2
    assert not page.undo_button.isEnabled() or finished


def test_a_lost_server_leaves_no_folder_chosen(qtbot: Any, make: Any) -> None:
    page, service = make(library())

    def gone(*_args: Any, **_more: Any) -> Any:
        raise DesktopServerDisconnected("The server did not answer.")

    service.execute_cover_only_batch = lambda *_args, **_more: {
        "run_id": "run-1",
        "status": "running",
        "progress": {"done": 0, "total": 11},
    }
    service.get_operation_run = gone
    key = _write_one(qtbot, page)
    said = page.message_label.text()
    assert "did not answer" in said and "Activity shows what was done." in said
    # Nobody knows what was written: the folder was read again and waits for a decision.
    assert service.called("list_again") == [key] and not chosen(page)
    assert _row(page, key).payload.decision == "waiting" and not page.apply_button.isEnabled()


def test_a_server_gets_no_more_pictures_than_it_keeps(
    qtbot: Any, make: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server holds only one part in memory. Every part matches the original preview."""

    monkeypatch.setattr("beatneat.automation.service._ARTWORK_PLAN_CACHE_MAX_BYTES", 2_500)
    asked: list[Any] = []
    page, service = make(
        [review(f"Album {index}", tracks=2, look=index) for index in range(1, 6)],
        confirm=lambda spec: not asked.append(spec),
    )
    service.writes_via_server, service.kept_plans = True, 2
    service.repeatable = True
    drawer(page).sheet.choose_clear.click()
    apply(qtbot, page)
    assert len(asked) == 1
    assert not chosen(page)
    assert [len(write["albums"]) for write in service.called("write")] == [2, 2, 1]
    # The memory also holds the images that are saved beside the songs.
    assert not page.apply_button.isEnabled()


# What a decision was made on -------------------------------------------------------------------


def test_a_replaced_folder_image_is_left_out_in_plain_words(qtbot: Any, make: Any) -> None:
    asked: list[Any] = []
    page, service = make(library(), confirm=lambda spec: not asked.append(spec))
    _choose_two(page)
    service.refused["Paper Moons"] = ValueError(
        "The chosen image file changed since it was reviewed (SHA-256 f7dc85e3... then)."
    )
    apply(qtbot, page)
    why = "Paper Moons: The picture changed after you saw it. Look at it again before you use it."
    assert why in asked[0].problems and "SHA-256" not in page.log.toPlainText()
    # It was read again and waits for a decision on the image that is there now.
    key = str(MUSIC / "Mara Quill" / "Paper Moons")
    assert key in service.called("list_again") and not chosen(page)
    assert _row(page, key).payload.decision == "waiting"


def test_no_decision_stays_on_a_folder_whose_songs_changed(qtbot: Any, make: Any) -> None:
    """The person kept a picture that every song had; then the songs got different ones."""

    tool = FolderArtworkTool()
    item = review("Paper Moons", now=300, new=1200)
    page, service = make([item, review("Glass Orchard", look=2)], tool=tool)
    key = str(item.folder)
    for decide in ("pick", "keep", "skip"):
        choose(page, "Paper Moons")
        panel = drawer(page)
        if decide == "pick":
            panel._pick(1)
        else:
            getattr(panel, decide).click()
        service.reviews[key] = replace(service.reviews[key], seen=(decide,) * 11)
        checks = len(service.called("list"))
        page.audit()
        idle(qtbot, page, lambda checks=checks: len(service.called("list")) == checks + 1)
        row = _row(page, key).payload
        assert (row.decision, row.picked, row.lane) == ("waiting", 0, "clear"), decide
        assert not tool.decided(key)


def test_the_question_names_the_folder_and_the_cover_each_song_has(qtbot: Any, make: Any) -> None:
    asked: list[Any] = []
    item = review("Paper Moons", tracks=3)
    small = item.counts[0][0]
    item = replace(item, counts=((small, 1),), seen=(small.digest, "", "refused"))
    page, _service = make([item], confirm=lambda spec: not asked.append(spec) and False)
    choose(page, "Paper Moons")
    drawer(page).use.click()
    apply(qtbot, page)
    rows = asked[0].rows
    assert rows[0].track == "Paper Moons · 01 Cinder.mp3"
    assert [row.before for row in rows] == [small.size, "No cover", "its current front cover"]


def test_a_folder_that_is_not_moved_has_its_reason(qtbot: Any, make: Any) -> None:
    asked: list[Any] = []
    page, service = make(library(), confirm=lambda spec: not asked.append(spec) and False)
    folder = MUSIC / "Compilations"
    service.preview_folder_art_quarantine = lambda *_args, **_more: {
        "folder_count": 1,
        "confirmation_id": "c",
        "members": [
            {"name": "Folder.jpg", "folder": str(folder), "path": str(folder / "Folder.jpg")}
        ],
        "recovery_paths": {
            str(folder / "Folder.jpg"): str(MUSIC.parent / "Recovery" / "Folder.jpg")
        },
        "skipped": [
            {"folder": "M:/Music/One", "reason": "single_album_folder"},
            {"folder": "M:/Music/Two", "reason": "unreadable", "message": "Access is denied."},
        ],
    }
    choose(page, "Compilations")
    page.run_action(QUARANTINE)
    idle(qtbot, page)
    assert asked[0].problems == (
        "M:/Music/One: It holds one album now, so its image stays.",
        "M:/Music/Two: Access is denied.",
    )


def test_the_comparison_reads_the_files_again(tmp_path: Path) -> None:
    before, after = cover_image(1), cover_image(2)
    paths = tuple(
        write_track(tmp_path / name, album="Paper Moons", cover=before)
        for name in ("01 A.mp3", "02 B.mp3")
    )
    shown = tuple(sha256(before).hexdigest() for _path in paths)
    item = replace(review("Paper Moons"), folder=tmp_path, paths=paths, seen=shown)
    assert changed_tracks(item) == ()
    write_track(paths[1], album="Paper Moons", cover=after)
    assert changed_tracks(item) == (paths[1],)
    paths[0].unlink()
    with pytest.raises(OSError):
        changed_tracks(item)


# Many folders -----------------------------------------------------------------------------------


def test_a_few_thousand_folders_stay_quick_and_draw_off_the_windows_thread(
    qtbot: Any, make: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import cover_pictures

    threads: set[int] = set()
    decode = cover_pictures.decode_image

    def decoded(*args: Any) -> Any:
        threads.add(threading.get_ident())
        return decode(*args)

    monkeypatch.setattr(cover_pictures, "decode_image", decoded)
    page, _service = make(
        [review(f"Album {index:04}", look=index % 9 + 1) for index in range(3000)]
    )
    panel = drawer(page)
    assert panel.sheet.model.rowCount() == 3000 and page.filter_value("state") == "clear"
    qtbot.waitUntil(lambda: bool(threads) and not panel._pictures.busy)
    assert threading.get_ident() not in threads
    first = panel.heading.text()
    started = time.perf_counter()
    panel.use.click()
    took = time.perf_counter() - started
    assert panel.heading.text() != first and len(chosen(page)) == 1
    assert took < 1.5, took
    bar = panel.sheet.view.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    place = bar.value()
    panel.sheet.view.setCurrentIndex(panel.sheet.view.indexAt(QPoint(60, 200)))
    # A card that was half in view moves in; the sheet stays where the person reads it.
    card = panel.sheet.view.gridSize().height()
    assert abs(bar.value() - place) < card and panel.heading.text() != "Album 0001"
    panel.use.click()
    # The sheet stays where the person reads it.
    assert abs(bar.value() - place) <= panel.sheet.view.gridSize().height() * 2


def test_the_table_comes_back_when_another_tool_opens(qtbot: Any, make: Any) -> None:
    from beatneat.ui.release_ids_tool import ReleaseIdsTool
    from beatneat.ui.tool_catalog import ADAPTERS

    page, _service = make(library())
    sheet = drawer(page).sheet
    assert not page.table.isVisible() and sheet.isVisible()
    page.open_tool(ReleaseIdsTool(), last_audit=None)
    assert page.table.isVisible() and not sheet.isVisible()
    assert page.table.focusProxy() is None
    page.open_tool(FolderArtworkTool(), last_audit=None)
    assert not page.table.isVisible() and drawer(page).sheet.isVisible()
    page.open_tool(ADAPTERS["comment_frames"], last_audit=None)
    assert page.table.isVisible()


def test_the_menu_and_the_buttons_have_names(make: Any) -> None:
    page, _service = make(library())
    panel = drawer(page)
    choose(page, "Orchid Avenue")
    panel.refresh_menu()
    assert all(
        action.text()
        for action in panel.others.menu().actions()
        if action.isVisible() and not action.isSeparator()
    )
    assert all(isinstance(action, QAction) for action in panel.others.menu().actions())
    for button in panel.findChildren(QPushButton):
        assert button.text() or not button.isVisibleTo(panel)


def test_the_drawer_settles_at_every_width(make: Any, qtbot: Any) -> None:
    """Its tiles stand beside or below each other by its width; its scroll bar never makes it
    change its mind."""

    page, _service = make([review("Paper Moons")])
    panel = drawer(page)
    for width in (*range(620, 1260, 80), 1000):
        page.resize(width, 420)
        qtbot.wait(80)
        fits = QSignalSpy(panel._width_timer.timeout)
        qtbot.wait(120)
        assert fits.count() == 0, width


def test_use_the_last_cover_keeps_it_in_view(qtbot: Any, make: Any) -> None:
    page, _service = make([replace(review("Paper Moons"), counts=())])
    panel = drawer(page)
    panel.use.click()
    assert page.filter_value("state") == "approved"
    assert panel.heading.text() == "Paper Moons" and panel.sheet.model.rowCount() == 1


def test_undo_reports_the_tracks_it_puts_back(qtbot: Any, make: Any) -> None:
    page, service = make(library())
    _write_one(qtbot, page)
    steps = []
    page.adapter.undo_with_progress(
        service,
        page._applied.undo_operation_id,
        lambda done, total, words: steps.append((done, total, words)),
    )
    assert steps[0][:2] == (0, 11)
    assert steps[-1][:2] == (11, 11) and "Putting back" in steps[-1][2]


def test_a_dropped_cover_plan_cannot_be_replaced_by_a_different_confirmation(
    qtbot: Any, make: Any
) -> None:
    page, service = make([review(f"Album {i}", tracks=2, look=i) for i in range(1, 4)])
    service.kept_plans = 1
    drawer(page).sheet.choose_clear.click()
    apply(qtbot, page)
    assert not service.called("write")
