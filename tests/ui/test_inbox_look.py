"""The Inbox pages in the real window: nothing is cut off and no two texts overlap."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtGui import QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QWidget
from tests.ui.inbox_pages import (
    INBOX,
    MUSIC,
    PREVIEW,
    RUNS,
    Rules,
    Service,
    context,
    hidden_controls,
    inbox_window,
)
from tests.ui.tidy_layout import layout_faults

from beatneat.application.standing_permission import PermissionLine
from beatneat.domain.inbox import Wider
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.inbox_look import Amber, Words, bold, column, joined
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

SIZES = ((1440, 900), (1080, 700))
PICTURES = os.environ.get("INBOX_PICTURES", "")
# How tall the drawings of a whole page are, at 1440 and at 1080 pixels width.
HEIGHTS = {
    "Settings": (2762, 2777),
    "SettingsFolder": (2153, 2205),
    "SetupMenus": (946, 1202),
    "InboxMenus": (1059, 1130),
    "Copy": (901, 919),
}
LOOKS = (
    ("light", "en", "medium"),
    ("dark", "en", "large"),
    ("light", "de", "large"),
    ("dark", "fr", "large"),
    ("light", "es", "large"),
)
SETTING = Wider("full_auto_moderate_evidence", "hold_track", "apply_confident_fields")


def settle(rounds: int = 6) -> None:
    for _ in range(rounds):
        QApplication.processEvents()


class Pages:
    """Every page of the Inbox, opened in the real window as a person would."""

    def __init__(self, window: Any, service: Service, rules: Rules, qtbot: Any) -> None:
        self.window, self.service, self.rules, self.qtbot = window, service, rules, qtbot

    def all(self) -> dict[str, Callable[[], Any]]:
        """By the names of the drawings."""

        full = f"{MUSIC} has no room left. 3 songs could not be moved. "
        full += "They are unharmed in the Inbox."
        return {
            "Settings": self.settings,
            "SettingsFolder": self.folder,
            "SetupMenus": self.setup,
            "InboxMenus": self.menus,
            "Inbox": self.inbox,
            "Copy": self.compare,
            "Album": self.album,
            "Activity": self.activity,
            "Permission": self.first_permission,
            "InboxAllow": self.allow,
            "Elsewhere": self.elsewhere,
            "AddTo": self.add_to,
            "RowHelp": self.row_help,
            "StatesFirst": self.first_time,
            "StatesNothing": self.nothing_new,
            "StatesAway": lambda: self.state(reason="away", since="13:30"),
            "StatesPaused": lambda: self.state(reason="person", since="14:10"),
            "StatesStopped": lambda: self.state(
                reason="space", since="14:22", waits=3, message=full
            ),
            "StatesMany": lambda: self.state(reason="daily_limit", total=1240, waits=1240),
        }

    def settings(self, folder: int = 0) -> QWidget:
        """Settings > Inbox, on the tab of all folders or of one."""

        self.window._open_documented_setting("library", "intakeFoldersEdit")
        workspace = self.window.settings_workspace
        self.qtbot.waitUntil(lambda: workspace.inbox_panel is not None, timeout=20000)
        panel: Any = workspace.inbox_panel
        if "intake_copies" not in panel.controls:
            panel.controls = panel.controls | hidden_controls(panel)
        panel.tabs.setCurrentIndex(folder)
        panel._tab(folder)
        settle()
        return panel

    def folder(self) -> QWidget:
        return self.settings(1)

    def inbox(self, choices: bool = False) -> Any:
        from beatneat.ui.navigation_map import Workspace
        from beatneat.ui.review_page import INBOX_PAGE

        self.window.navigation.setCurrentRow(int(Workspace.REVIEW))
        page = self.window.review_page.intake_inbox
        if page._page is not None:
            page._page.reject()
        self.window.review_page.review_queue_tabs.setCurrentIndex(INBOX_PAGE)
        page.reload()
        self.qtbot.waitUntil(lambda: not page._reader.busy and not page._covers.busy)
        settle()
        page.folders.open = choices
        page.folders._join()
        settle()
        return page

    def menus(self) -> Any:
        return self.inbox(choices=True)

    def state(self, **status: Any) -> Any:
        before = self.service.status
        self.service.status = before | {"counts": {}, "held": {}} | status
        try:
            return self.inbox()
        finally:
            self.service.status = before

    def first_time(self) -> Any:
        folders, songs = self.rules.items, self.service.songs
        self.rules.items = self.service.songs = ()
        try:
            return self.inbox()
        finally:
            self.rules.items, self.service.songs = folders, songs

    def nothing_new(self) -> Any:
        songs, self.service.songs = self.service.songs, ()
        try:
            return self.state(total=0, waits=0, way=0, filed_today=0, running=False, runs=())
        finally:
            self.service.songs = songs

    def compare(self) -> Any:
        page = self.inbox()
        page._open(1)
        page._page._decide = lambda *_answer: True
        page._page.picks.cards["new"].button.click()
        self.qtbot.waitUntil(lambda: not page._page._reader.busy)
        settle()
        return page._page

    def album(self) -> Any:
        page = self.inbox()
        page._open(0)
        album = page._page
        album._decide = lambda *_answer: True
        album.then.show()
        album.picks.cards["1"].button.click()
        settle()
        return album

    def setup(self, prepare: bool = False) -> Any:
        page = self.inbox()
        page._setup()
        self.qtbot.waitUntil(lambda: page._page is not None)
        setup = page._page
        # As it is once a new folder can get its permission here.
        setup.can_preview = True
        setup.path.setText(str(INBOX))
        setup._edit(
            {
                "check_schedule": "every_15_minutes",
                "destination": MUSIC,
                "playlist": "New Music",
                "playlist_programs": ("plex", "kodi"),
            }
        )
        self.qtbot.waitUntil(lambda: not setup.access_line.isHidden())
        return setup

    def permission(self, *new: Wider, settings: bool = False) -> QDialog:
        from beatneat.ui.inbox_permission import PermissionDialog

        preview = replace(PREVIEW, new=new)
        if new:
            loses = PermissionLine("copy_would_lose", "before a whole album is replaced")
            preview = replace(preview, asks=(*preview.asks, loses))
        return PermissionDialog(self.rules, INBOX, preview, self.window, settings=settings)

    def first_permission(self) -> QDialog:
        self.setup()
        return self.permission()

    def allow(self) -> QDialog:
        self.menus()
        return self.permission(Wider("copies", "ask", "better"))

    def elsewhere(self) -> QDialog:
        self.settings()
        return self.permission(SETTING, settings=True)

    def row_help(self) -> QDialog:
        from beatneat.ui import messages_inbox as m
        from beatneat.ui.inbox_choices import explained, options
        from beatneat.ui.inbox_settings import RowHelp

        offered = context()
        names = options(self.rules.items[0].choices, offered)["copies"]
        choices = [(name, explained("copies", value, offered)) for value, name in names.items()]
        return RowHelp(self.settings(), m.INBOX_COPIES(), m.INBOX_GO_HINT(), choices)

    def add_to(self) -> QDialog:
        from beatneat.ui.add_to_playlist import AddToPlaylist
        from beatneat.ui.navigation_map import Workspace

        self.window.navigation.setCurrentRow(int(Workspace.LIBRARY))
        songs = tuple(MUSIC / f"{number:02d}.flac" for number in range(1, 13))
        dialog = AddToPlaylist(songs, context(), lambda: self.service, self.window)
        self.qtbot.waitUntil(lambda: dialog.playlist.count() == 4)
        dialog.names.cards["0"].button.click()
        self.qtbot.waitUntil(dialog.confirm.isEnabled)
        return dialog

    def activity(self) -> QWidget:
        from beatneat.ui.navigation_map import Workspace

        self.window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        self.window.activity_workspace.show_inbox_runs(
            RUNS, lambda: self.service, writable=lambda: True
        )
        settle()
        return self.window.activity_workspace


@pytest.fixture
def pages(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[Pages]:
    rules, service = Rules(), Service()
    theme = getattr(request, "param", os.environ.get("INBOX_THEME", "light"))
    theme, language, text = theme if isinstance(theme, tuple) else (theme, "en", "medium")
    theme = "midnight" if theme == "dark" else theme
    with (
        using_catalog(load_catalog(language)),
        inbox_window(
            monkeypatch, tmp_path, rules=rules, service=service, theme=theme, text=text
        ) as window,
    ):
        window.show()
        yield Pages(window, service, rules, qtbot)


def picture(window: QWidget, dialog: QDialog | None) -> QPixmap:
    """The window, and in its middle the dialog that stands above it."""

    if (focus := QApplication.focusWidget()) is not None:
        focus.clearFocus()
    settle()
    shown = window.grab()
    if dialog is None:
        return shown
    dialog.show()
    settle()
    above = dialog.grab()
    place = QPoint((window.width() - dialog.width()) // 2, (window.height() - dialog.height()) // 2)
    painter = QPainter(shown)
    painter.drawPixmap(place, above)
    painter.setPen(QPen(Qt.GlobalColor.gray, 1))
    painter.drawRect(place.x() - 1, place.y() - 1, dialog.width() + 1, dialog.height() + 1)
    painter.end()
    dialog.reject()
    return shown


def other_colours(shown: QWidget) -> list[str]:
    """Texts with words in a colour of the other theme, which nobody could read."""

    known = {colour.lower() for colour in tokens_of(shown).values()}
    texts = [label.text() for label in shown.findChildren(Words)]
    return [
        f"a colour of the other theme in “{text}”"
        for text in texts
        if {colour.lower() for colour in re.findall(r"color:([^;\"]+)", text)} - known
    ]


def faults_of(pages: Pages) -> list[str]:
    """What is cut off or overlaps, on any page at any size."""

    found: list[str] = []
    for width, height in SIZES:
        pages.window.resize(width, height)
        settle()
        for name, show in pages.all().items():
            shown = show()
            if isinstance(shown, QDialog):
                shown.show()
            settle()
            faults = layout_faults(shown) + other_colours(shown)
            found += [f"{name} at {width}: {fault}" for fault in faults]
            if isinstance(shown, QDialog):
                shown.reject()
    return found


class Windows(QObject):
    """Notes each part of a page that opens as a window of its own.

    A part that is shown before it stands in its page does: it flashes on the screen, and it
    takes the keyboard from the page.
    """

    def __init__(self) -> None:
        super().__init__()
        self.opened: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QWidget)
            and watched.windowType() in {Qt.WindowType.Widget, Qt.WindowType.Window}
            and watched.isWindow()
        ):
            said = watched.accessibleName() or watched.objectName()
            self.opened.append(f"{type(watched).__name__} “{said}”")
        return False


def test_no_part_of_a_page_opens_a_window_of_its_own(pages: Pages) -> None:
    windows, found = Windows(), []
    app = QApplication.instance()
    assert app is not None
    for name, show in pages.all().items():
        app.installEventFilter(windows)
        try:
            shown = show()
        finally:
            app.removeEventFilter(windows)
        if isinstance(shown, QDialog):
            shown.reject()
        found += [f"{name}: {opened}" for opened in windows.opened]
        windows.opened.clear()
    assert not found, "\n" + "\n".join(found)


@pytest.mark.parametrize("pages", LOOKS, indirect=True, ids="-".join)
def test_nothing_is_cut_off_or_overlaps(pages: Pages) -> None:
    assert pages.window.isVisible()
    found = faults_of(pages)
    assert not found, "\n" + "\n".join(found)


def test_words_follow_the_theme(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    words = Words(joined(bold("Every song"), "gets a backup"), "soft")
    host.setLayout(column(words, amber := Amber("Changes files", "with one Undo")))
    for theme in ("light", "midnight", "light"):
        host.setStyleSheet(stylesheet_for_theme(theme, "medium"))
        host.show()
        settle()
        assert THEME_TOKENS[theme]["text"] in words.text()
        assert THEME_TOKENS[theme]["write_text"] in amber.words.text()


def test_nothing_is_cut_off_at_200_percent() -> None:
    """The scale factor is read when Qt starts, so this runs in a process of its own."""

    if os.environ.get("QT_SCALE_FACTOR"):
        pytest.skip("this is the scaled process")
    words = ["-q", "-p", "no:cacheprovider", "-W", "ignore", __file__, "-k", "dark-en or light-de"]
    done = subprocess.run(
        [sys.executable, "-m", "pytest", *words],
        cwd=Path(__file__).parents[2],
        env={**os.environ, "QT_SCALE_FACTOR": "2", "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-6000:]
    assert "2 passed" in done.stdout


@pytest.mark.skipif(not PICTURES, reason="only to look at the pages")
def test_pictures(pages: Pages) -> None:
    """Pictures of the pages, as large as the drawings (INBOX_PICTURES: the folder)."""

    wanted = os.environ.get("INBOX_PAGES", "")
    theme = os.environ.get("INBOX_THEME", "light").title()
    window = pages.window
    for name, show in pages.all().items():
        wide, narrow = HEIGHTS.get(name, (900, 700))
        if wanted and name not in wanted.split(","):
            continue
        for width, height in ((1440, wide), (1080, narrow)):
            window.resize(width, height)
            settle()
            shown = show()
            pages.qtbot.wait(250)
            dialog = shown if isinstance(shown, QDialog) else None
            suffix = theme + ("" if width == 1440 else "1080")
            picture(window, dialog).save(str(Path(PICTURES) / f"{name}-{suffix}.png"))
