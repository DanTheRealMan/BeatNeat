"""Only a checked scope can say what happened to an arrival."""

import os
from dataclasses import replace
from pathlib import Path
from threading import Event, current_thread, main_thread

import pytest
import shiboken6
from PySide6.QtWidgets import QScrollArea

from beatneat.application.standing_permission import PermissionLine, PermissionPreview
from beatneat.config import UserSettings
from beatneat.domain.inbox import InboxChoices, InboxFolder, Wider
from beatneat.ui.add_to_playlist import AddToPlaylist
from beatneat.ui.inbox_choices import MenuContext
from beatneat.ui.inbox_page import Album, Compare, InboxActivity, InboxPage
from beatneat.ui.inbox_permission import PermissionDialog
from beatneat.ui.inbox_settings import InboxSettings
from beatneat.ui.inbox_setup import InboxSetup
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.thread_lifetime import running_detached_threads


class Example:
    def __init__(self):
        self.folder = Path("Incoming") / ("a" * 110)
        self.requests = []
        self.albums = [
            {
                "path": f"Song {i}.flac",
                "title": f"Song {i}",
                "state": "waits",
                "reason": "Two copies",
                "library_path": "Library/song.flac",
                "new": {"Format": "FLAC"},
                "old": {"Format": "MP3"},
                "tracks": [{"title": f"Song {i}", "state": "waits"}],
            }
            for i in range(2000)
        ]
        self.runs = [{"run_id": "one", "summary": "10 songs", "songs": ["Song 1.flac"]}]

    def folders(self):
        return (InboxFolder(self.folder, self.choices(self.folder), frozenset({"copies"})),)

    def choices(self, path):
        return InboxChoices(check_schedule="hourly", copies="better")

    def invoke(self, operation, params):
        assert current_thread() is not main_thread()
        self.requests.append((operation, params))
        if operation == "library.intake.status":
            return {"folders": [{"path": str(self.folder), "waits": 2000, "runs": self.runs}]}
        if operation == "library.intake.arrivals.list":
            assert params["limit"] == 100
            start = params["offset"]
            return {"items": self.albums[start : start + 100], "total": 2000}
        if operation == "playlists.songs.add.preview":
            if "paths" not in params:
                return {
                    "status": "listed",
                    "playlists": [
                        {"playlist_id": "1", "name": "Mix", "count": 7, "available": True},
                        {
                            "playlist_id": "2",
                            "name": "Smart",
                            "count": 12,
                            "available": False,
                            "reason": "Automatic",
                        },
                    ],
                }
            return {
                "status": "ready",
                "confirmation_id": "one",
                "new": 1,
                "already": 0,
                "unknown": 0,
                "name": "Mix",
            }
        if operation == "playlists.songs.add.execute":
            return {"status": "added", "addition_id": "one", "added": 1}
        if operation.endswith(".preview"):
            return {
                "confirmation_id": "one",
                "status": "ready",
                "items": [{"path": "Song 1.flac", "steps": ["write"]}],
            }
        if operation == "library.intake.undo.execute":
            return {"status": "undone"}
        return {}


def test_resizing_and_ordering_songs_keeps_each_action_with_its_own_song(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QHeaderView, QPushButton

    from beatneat.ui.inbox_table import SongTable

    table = SongTable("Waiting", ("Song", "Why", ""), (3, 4, 0))
    qtbot.addWidget(table)
    opened = []
    for title in ("South", "North"):
        row = table.add(((title, "", "song"), ("Two copies", "", ""), ("", "", "")))
        button = QPushButton("Compare")
        button.clicked.connect(lambda _checked=False, i=row: opened.append(i))
        table.set_button(row, 2, button)
    table.resize(640, 200)
    table.show()
    table.fit()
    header = table.horizontalHeader()
    assert header.sectionResizeMode(0) == QHeaderView.ResizeMode.Interactive
    assert header.sectionsClickable() and header.isSortIndicatorShown()
    header.resizeSection(0, 158)
    table.fit()
    assert table.columnWidth(0) == 158
    header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
    first = table.verticalHeader().logicalIndex(0)
    assert first == 1 and table.item(first, 0).text() == "North"
    table._button(first, 2).click()
    assert opened == [1]


def test_copy_override(qtbot):
    sample = Example()
    ctx = MenuContext(UserSettings())
    dialog = Compare(sample.albums[0], sample.choices(sample.folder), ctx)
    qtbot.addWidget(dialog)
    dialog.tags.setCurrentIndex(1)
    assert dialog.tags.currentData() == "new"
    assert sample.choices(sample.folder).copy_tags == "old"
    assert not dialog.confirm.isEnabled()


def test_compare_explains_the_first_choice_even_without_a_writer(qtbot):
    sample = Example()
    ctx = MenuContext(UserSettings(), (), (), ())
    page = Compare(sample.albums[0], sample.choices(sample.folder), ctx)
    qtbot.addWidget(page)
    assert page.confirm.text() == "Go on"
    assert not page.confirm.isEnabled()
    assert page.detail.itemAt(0).widget().text() == (
        "Choose which one stays. Then you see here what happens."
    )
    page.picks.cards["old"].button.click()
    assert not page.confirm.isEnabled()
    assert "preview" in page.detail.itemAt(0).widget().text()


def test_compare_requires_the_current_preview_and_explains_a_refusal(qtbot):
    sample = Example()
    item = dict(sample.albums[0], effects={"old": {"old": "Keep the library copy."}})
    ctx = MenuContext(UserSettings(), (), (), ())
    calls = []
    page = Compare(
        item, sample.choices(sample.folder), ctx, decide=lambda *a: calls.append(a) or False
    )
    qtbot.addWidget(page)
    page.picks.cards["old"].button.click()
    assert page.confirm.isEnabled()
    page.tags.setCurrentIndex(1)
    assert not page.confirm.isEnabled()
    page.confirm.click()
    assert not calls
    page.tags.setCurrentIndex(0)
    page.confirm.click()
    assert calls == [("old", "old")]
    assert not page.confirm.isEnabled()
    assert "refused" in page.detail.itemAt(0).widget().text()
    assert page.promise.words.said == page.detail.itemAt(0).widget().said


def test_playlist_frozen_preview_and_undo(qtbot):
    sample = Example()
    ctx = MenuContext(UserSettings(), (), ("Mix",), ("plex", "kodi"))
    dialog = AddToPlaylist((Path("Song.flac"),), ctx, lambda: sample)
    qtbot.addWidget(dialog)
    assert dialog.program.count() == 7
    dialog.show()
    qtbot.waitUntil(lambda: dialog.playlist.count() == 2)
    assert not dialog.playlist.model().item(1).isEnabled()
    dialog.playlist.setCurrentIndex(0)
    qtbot.waitUntil(dialog.confirm.isEnabled)
    assert all("execute" not in key for key, _ in sample.requests)
    dialog.playlist.setEditText("")
    assert not dialog.confirm.isEnabled()
    dialog.playlist.setEditText("Mix")
    qtbot.waitUntil(dialog.confirm.isEnabled)
    assert sample.requests[-1][1]["playlist_id"] == "1"
    dialog.confirm.click()
    qtbot.waitUntil(lambda: any(k.endswith(".execute") for k, p in sample.requests))
    assert sample.requests[-1][1]["confirmation_id"] == "one"
    activity = InboxActivity(sample.runs, lambda: sample)
    qtbot.addWidget(activity)
    assert activity.table.rowCount() == 1
    assert not activity.undo.isEnabled()


@pytest.mark.parametrize("width", [1080, 1440])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_pages(qtbot, width, theme):
    sample = Example()
    sample.folder = Path("Incoming") / "New albums"
    sample.albums[0]["new"] = {
        "Format": "FLAC",
        "Size": "27 MB",
        "Length": "4:06",
        "Tags": "Artist and title",
        "Cover": "None",
    }
    sample.albums[0]["old"] = {
        "Format": "MP3",
        "Size": "6 MB",
        "Length": "4:06",
        "Tags": "Complete",
        "Cover": "1000 x 1000",
    }
    sample.albums[0]["tracks"] = [
        {"title": f"Song {n}", "length": "4:06", "state_text": "Waiting"} for n in range(1, 11)
    ]
    sample.albums[0]["candidates"] = [{"title": "Album version"}, {"title": "Long version"}]
    ctx = MenuContext(UserSettings(), (Path("Library"),), ("Mix",), ("plex", "kodi"))
    preview = PermissionPreview(
        "once",
        (PermissionLine("tags", "Write tags"),),
        (),
        (PermissionLine("delete", "Delete a song for good"),),
    )
    page = InboxPage(sample, ctx, lambda: sample)
    qtbot.addWidget(page)
    page.reload()
    qtbot.waitUntil(lambda: page.waiting.rowCount() == 100)
    setup = InboxSetup(ctx)
    setup.path.setText(str(sample.folder))
    for name, widget in [
        ("setup", setup),
        ("permission", PermissionDialog(sample, sample.folder, preview)),
        (
            "wider",
            PermissionDialog(
                sample,
                sample.folder,
                replace(preview, new=(Wider("Copies", "Ask me", "Keep both"),)),
            ),
        ),
        ("inbox", page),
        ("compare", Compare(sample.albums[0], sample.choices(sample.folder), ctx)),
        ("album", Album(sample.albums[0])),
        ("activity", InboxActivity(sample.runs, lambda: sample)),
        ("playlist", AddToPlaylist((Path("Song.flac"),), ctx, lambda: sample)),
        ("all", InboxSettings(sample, ctx)),
        ("folder", InboxSettings(sample, ctx)),
    ]:
        if isinstance(widget, InboxSettings):
            if name == "folder":
                widget.tabs.setCurrentIndex(1)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(widget)
            widget = scroll
        if widget is not page:
            qtbot.addWidget(widget)
        widget.setStyleSheet(stylesheet_for_theme("midnight" if theme == "dark" else theme))
        widget.resize(width, 800 if width == 1080 else 900)
        widget.show()
        qtbot.waitExposed(widget)
        assert widget.width() <= width, name
        if widget is page:
            button = page.waiting.cellWidget(0, 2)
            assert page.waiting.rowHeight(0) >= button.sizeHint().height()
        if name == "folder":
            assert widget.widget().rows["destination"].currentData() is False
        if widget is setup:
            from PySide6.QtWidgets import QPushButton

            link = setup.cards[3].findChild(QPushButton)
            assert all(
                link.fontMetrics().horizontalAdvance(line) <= link.width() - 12
                for line in link.words().splitlines()
            )
        if output := os.environ.get("INBOX_PICTURES"):
            target = Path(output) / f"{name}-{width}-{theme}.png"
            assert widget.grab().save(str(target))
        widget.hide()
        # Outside the window, whose end waits for them, nothing else lets the reads go.
        for runner in widget.findChildren(TaskRunner):
            runner.leave_read()


def test_a_page_closes_while_it_still_reads(qtbot):
    sample, held = Example(), Event()

    def invoke(operation, params):
        if operation == "library.duplicates.waveforms":
            held.wait(10)
        return {}

    page = InboxPage(sample, MenuContext(UserSettings(), (Path("Library"),)), lambda: sample)
    qtbot.addWidget(page)
    sample.invoke = invoke
    choices = sample.choices(sample.folder)
    compare = Compare(sample.albums[0], choices, page.ctx, service=lambda: sample)
    page.show_page(compare)
    assert compare.findChild(TaskRunner).busy
    compare.reject()
    qtbot.waitUntil(lambda: not shiboken6.isValid(compare))
    assert running_detached_threads() == 1
    held.set()
    qtbot.waitUntil(lambda: running_detached_threads() == 0)


def test_everything_offers_only_a_run_preview_for_an_inbox_row():
    from types import SimpleNamespace

    from beatneat.ui.activity_wiring import ActivityController

    row = SimpleNamespace(
        source="inbox",
        journal="inbox",
        undo_operation="library.intake.undo.preview",
        undo_operation_id="one",
        undo_parts=(),
    )
    assert ActivityController._tool_undo(row)
    row.undo_operation = "library.intake.undo.execute"
    assert not ActivityController._tool_undo(row)


@pytest.mark.parametrize("accept", [True, False])
def test_everything_uses_one_inbox_confirmation(monkeypatch, accept):
    from types import SimpleNamespace

    from beatneat.ui import inbox_activity
    from beatneat.ui.activity_wiring import ActivityController

    entry = SimpleNamespace(journal="inbox", key="inbox:one", undo_operation_id="one")
    shown, executed = [], []
    controller = SimpleNamespace(
        _closed=False,
        _undo_entry=entry,
        _window=object(),
        _finish_picture_job=lambda: None,
        update_undo_state=lambda: None,
        workspace=SimpleNamespace(forget_detail=lambda key: None),
        _inbox_undo=lambda row, token: executed.append((row, token)),
    )
    monkeypatch.setattr(
        inbox_activity, "confirm_list", lambda parent, title, words: shown.append(words) or accept
    )
    result = dict(
        status="ready",
        confirmation_id="preview",
        items=[dict(path="New.flac", steps=["write", "file"])],
        left=[dict(path="Kept.flac", message="Changed")],
        playlist_entries=[
            dict(
                program="plex",
                playlist_id="7",
                playlist="Starlight",
                title="First light",
                path="New.flac",
                count=1,
            )
        ],
    )
    ActivityController._on_tool_undone(controller, "library.intake.undo.preview", result)
    assert len(shown) == 1 and "New.flac" in shown[0] and "Kept.flac" in shown[0]
    assert 'Your playlist "Starlight" holds "First light" too.' in shown[0]
    assert "Plex drops that entry when the song leaves the library." in shown[0]
    assert executed == ([(entry, "preview")] if accept else [])


def test_playlist_warning_comes_before_a_long_list():
    from beatneat.ui.inbox_activity import run_summary

    summary = run_summary(
        dict(
            items=[dict(path="New.flac", steps=["file"])],
            playlist_entries=[
                dict(
                    program="plex",
                    playlist_id=str(i),
                    playlist=f"Mix {i}",
                    title=f"Song {i}",
                    path=str(i),
                    count=2,
                )
                for i in range(20)
            ],
            playlists_unchecked=["jellyfin"],
        )
    )
    assert "40" in summary and "20" in summary and "Mix 0" in summary and "Song 0" in summary
    assert "Mix 19" not in summary
    assert "Jellyfin" in summary and "can't tell" in summary
    assert summary.index("Mix 0") < summary.index("New.flac")


def test_playlist_file_warning_explains_the_old_path():
    from beatneat.ui.inbox_activity import run_summary

    summary = run_summary(
        dict(
            items=[],
            playlist_entries=[
                dict(program="kodi", playlist_id="1", playlist="Evening", title="Morning", count=1)
            ],
        )
    )
    assert "Kodi" in summary and '"Morning" in "Evening"' in summary
    assert "may stop playing" in summary


def test_undo_only_after_confirmed_preview(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    sample = Example()
    activity = InboxActivity(
        [dict(sample.runs[0], can_undo=True, songs=["Song 1.flac", "Song 2.flac"])], lambda: sample
    )
    qtbot.addWidget(activity)
    activity.show()
    activity.table.setCurrentCell(0, 0)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.No)
    activity.undo.click()
    qtbot.waitUntil(lambda: len(sample.requests) == 1 and not activity.runner.busy)
    assert sample.requests == [("library.intake.undo.preview", {"run_id": "one"})]
    activity.table.setCurrentCell(0, 0)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes)
    activity.albums._button(0, 3).click()
    qtbot.waitUntil(lambda: len(sample.requests) == 3 and not activity.runner.busy)
    assert sample.requests[1][1]["song"] == "Song 1.flac"
    assert sample.requests[2] == ("library.intake.undo.execute", {"confirmation_id": "one"})

    activity.table.setCurrentCell(0, 0)
    assert activity.table.item(0, 1).text() == "10 songs"
    assert activity.undo.isEnabled()
    assert activity.albums._button(0, 3) is None
    assert activity.albums._button(1, 3).isEnabled()


@pytest.mark.parametrize("blocked", ["refused", "read_only"])
def test_undo_rechecks_the_preview_and_current_access(qtbot, monkeypatch, blocked):
    from PySide6.QtWidgets import QMessageBox

    class Changing(Example):
        def invoke(self, operation, params):
            result = super().invoke(operation, params)
            if blocked == "refused":
                result.update(can_undo=False, status="blocked")
            return result

    sample = Changing()
    writable = True
    access = {"writable": lambda: writable} if blocked == "read_only" else {}
    view = InboxActivity([dict(sample.runs[0], can_undo=True)], lambda: sample, **access)
    qtbot.addWidget(view)
    view.table.setCurrentCell(0, 0)
    asked = []

    def confirm(self):
        nonlocal writable
        asked.append(True)
        writable = False
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "exec", confirm)
    view.undo.click()
    qtbot.waitUntil(lambda: len(sample.requests) >= 1 and not view.runner.busy)
    assert bool(asked) == (blocked == "read_only")
    assert sample.requests == [("library.intake.undo.preview", {"run_id": "one"})]


def test_playlist_undo_uses_addition_id_and_second_preview(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    class Playlist:
        def __init__(self):
            self.requests = []

        def invoke(self, key, params):
            self.requests.append((key, params))
            if key.endswith(".preview"):
                return {"status": "ready", "remove": 1, "restore": 0, "confirmation_id": "undo"}
            return {"status": "undone"}

    service = Playlist()
    view = InboxActivity(
        [{"run_id": "one", "summary": "Mix", "addition_id": "saved", "can_undo": True}],
        lambda: service,
    )
    qtbot.addWidget(view)
    view.table.setCurrentCell(0, 0)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes)
    view.undo.click()
    qtbot.waitUntil(lambda: len(service.requests) == 2 and not view.runner.busy)
    assert service.requests == [
        ("playlists.songs.add.undo.preview", {"addition_id": "saved"}),
        ("playlists.songs.add.undo.execute", {"confirmation_id": "undo"}),
    ]


def test_folder_states_are_not_steps_or_todays_arrivals(qtbot):
    from beatneat.ui.inbox_look import Words
    from beatneat.ui.inbox_page import read_page
    from beatneat.ui.inbox_progress import progress

    sample = Example()
    info = dict(
        folder=str(sample.folder),
        paused=False,
        running=True,
        filed_today=7,
        states={"waits": 1, "filed": 20, "working": 2, "left": 1, "undone": 1},
        counts={"playlist": 20, "file": 1, "landed": 4},
        next="11:45",
        seconds_left=120,
        reason="",
        message="",
    )
    state = progress(info)
    assert (state.filed, state.waits, state.way, state.next) == (20, 1, 2, "11:45")
    assert state.running and state.left and not state.counted
    sample.invoke = lambda op, args: (
        {"folders": [info]}
        if op.endswith("status")
        else {
            "items": [
                {
                    "state": "left",
                    "path": "Envelope.zip",
                    "reason": "archive",
                    "message": "Leave this archive here.",
                }
            ],
            "total": 25,
        }
    )
    page = InboxPage(sample, MenuContext(UserSettings()), lambda: sample)
    qtbot.addWidget(page)
    page._show("inbox", read_page(sample, lambda: sample, None, 0))
    assert not page.pause.isHidden() and not page.check.isEnabled()
    assert page.no_waits.isHidden()
    assert page.filed.rowCount() == 0
    assert page.filed_list.number.text() == "7"
    assert "1 archive" in page.filed_list.foot.said
    assert not page.filed_list.link.isHidden()
    assert not any(w.said == "archive" for w in page.findChildren(Words))
    assert not progress(dict(info, running=False)).left


def test_home_points_to_exact_folder_and_ignores_a_clean_check():
    from beatneat.ui.inbox_progress import home_needs

    rows = home_needs(
        [
            dict(folder="One", reason="failed", message="Check the drive.", states={}),
            dict(folder="Two", reason="", states={"waits": 3}),
            dict(folder="Three", states={"filed": 5}),
        ]
    )
    assert [row.destination for row in rows] == ["intake:One", "intake:Two"]
    assert rows[0].why == "Check the drive."
    assert all(row.tone == "attention" and row.action for row in rows)


def test_partial_undo_lists_every_reason_and_playlist_line(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    sample = Example()
    calls = []

    def invoke(op, args):
        calls.append(args)
        if op.endswith("preview"):
            return dict(
                status="ready",
                confirmation_id="once",
                items=[dict(path="North.flac", steps=["file"])],
            )
        return dict(
            status="partial",
            left=[
                dict(path="East.flac", reason="changed", message="New bytes."),
                dict(path="South.flac", reason="undo", message="Check the copy."),
            ],
            playlist_left=["West.flac"],
            playlists_left=[dict(path="Road.m3u8", code="changed", message="Edited later.")],
        )

    sample.invoke = invoke
    view = InboxActivity([dict(sample.runs[0], can_undo=True)], lambda: sample)
    qtbot.addWidget(view)
    observed = []

    def accept(box):
        observed.append(box.text())
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "exec", accept)
    view.undo.click()
    qtbot.waitUntil(lambda: not view.runner.busy and bool(view.note.said))
    assert observed and "North.flac" in observed[0]
    assert calls[-1] == {"confirmation_id": "once"}
    for part in ("East.flac", "South.flac", "New bytes.", "Check the copy.", "West.flac"):
        assert part in view.note.said
    assert "Road.m3u8 · Edited later." in view.note.said
    assert "changed" not in view.note.said
    assert not view.undo.isEnabled()


def test_setup_explains_cover_wait(qtbot):
    from beatneat.ui.inbox_look import Words

    setup = InboxSetup(MenuContext(UserSettings()))
    qtbot.addWidget(setup)
    assert any(
        "embed" in w.said.lower() and "wait" in w.said.lower() for w in setup.findChildren(Words)
    )


def test_only_this_folder_runs_and_stop_stays_available(qtbot):
    sample = Example()
    active = [False]

    def invoke(op, args):
        assert current_thread() is not main_thread()
        if op.endswith(".status"):
            return {
                "folders": [
                    dict(folder=str(sample.folder), running=active[0], states={}, counts={})
                ]
            }
        if op.endswith(".list"):
            return dict(total=0, items=[])
        sample.requests.append((op, args))
        active[0] = op.endswith(".run")
        return {"status": "running", "run_id": "worker"}

    sample.invoke = invoke
    page = InboxPage(sample, MenuContext(UserSettings()), lambda: sample)
    qtbot.addWidget(page)
    page.show()
    page.reload()
    qtbot.waitUntil(lambda: page.check.isEnabled())
    page.check.click()
    qtbot.waitUntil(lambda: not page._action.busy and not page._reader.busy)
    assert sample.requests == [("library.intake.run", {"folder": str(sample.folder)})]
    assert page.pause.isVisible() and page.pause.isEnabled()
    page.pause.click()
    qtbot.waitUntil(lambda: len(sample.requests) == 2)
    assert sample.requests[-1] == ("library.intake.pause", {"folder": str(sample.folder)})


def test_recovery_count_reads_as_part_of_the_run():
    from beatneat.ui.inbox_activity import activity_row

    row = activity_row(dict(folder="Box", states={"filed": 2, "removed_as_copy": 1}, songs=[]))
    assert row["title"].endswith(", in the recovery folder · 1")


def test_real_run_summary_separates_waits_and_shared_playlist():
    from beatneat.ui.inbox_activity import activity_row

    row = activity_row(
        dict(
            run_id="r",
            folder="Batch",
            states={"waits": 1, "filed": 3},
            songs=[
                {"path": "North.flac", "state": "filed", "undo": True, "shared": True},
                {"path": "West.flac", "state": "waits", "message": "Check the name."},
            ],
        )
    )
    assert "3" in row["title"] and "1" in row["title"] and row["title"] != "r"
    assert row["can_undo"] and not row["songs"]
    assert row["albums"][1]["changed"] == "Check the name."


def test_open_album_keeps_each_undo_bound_to_its_arrival(qtbot, monkeypatch):
    from beatneat.ui.inbox_activity import activity_row
    from beatneat.ui.inbox_table import ABOUT

    sample = Example()
    paths = [str(Path("Box/Record") / f"{n}.mp3") for n in range(3)]
    songs = [
        dict(
            path=path,
            library_path=str(Path("Library/Record") / f"{n}.mp3"),
            state="filed",
            title=f"Title {n}",
            artist="Band",
            album="Record",
            undo=True,
            shared=n == 0,
        )
        for n, path in enumerate(paths)
    ]
    row = activity_row(dict(run_id="one", folder="Box", states={"filed": 3}, songs=songs))
    activity = InboxActivity([row], lambda: sample)
    qtbot.addWidget(activity)
    table = activity.albums
    assert table.rowCount() == 1 and table.item(0, 0).text() == "Record"
    assert table.item(0, 1).text() == str(Path("Library/Record"))
    table._button(0, 3).click()
    assert table.rowCount() == 4 and table.item(2, 0).text() == "Title 1"
    assert "Band" in table.kept(2, 0, ABOUT)
    assert table.item(2, 1).text() == songs[1]["library_path"]
    assert table._button(1, 3) is None
    monkeypatch.setattr("beatneat.ui.inbox_activity.confirm_list", lambda *_: False)
    table._button(2, 3).click()
    qtbot.waitUntil(lambda: bool(sample.requests) and not activity.runner.busy)
    assert sample.requests == [("library.intake.undo.preview", {"run_id": "one", "song": paths[1]})]


def test_saved_waits_and_today_are_distinct_from_the_rest_of_the_run(qtbot):
    from datetime import datetime, timedelta

    from beatneat.ui.inbox_progress import progress
    from beatneat.ui.inbox_table import ABOUT

    sample = Example()
    page = InboxPage(sample, MenuContext(UserSettings()), lambda: sample)
    qtbot.addWidget(page)
    page.folder = Path("Box")
    now = datetime.now().astimezone()
    items = [
        dict(
            path="Box/a.mp3",
            state="waits",
            title="River",
            artist="Band",
            album="Record",
            album_filed=9,
            album_total=10,
            answer="compare",
            compare_path="Shelf/a.mp3",
            message="Both copies are equally good.",
        ),
        dict(path="Box/b.mp3", state="waits", untagged=True, answer="name", folder="Box"),
        dict(
            path="Box/c.mp3", state="filed", library_path="Shelf/c.mp3", changed_at=now.isoformat()
        ),
        dict(path="Box/d.mp3", state="filed", changed_at=(now - timedelta(days=1)).isoformat()),
        dict(path="Box/New/e.mp3", state="working", album="Morning", step="read"),
        dict(path="Box/New/f.mp3", state="working", album="Morning", step="read"),
    ]
    page._rows(items, progress(dict(states={"filed": 23, "working": 2, "waits": 2})))
    assert "9 of 10 songs filed" in page.waiting.kept(0, 0, ABOUT)
    assert page.waiting._button(0, 2).text() == "Compare…"
    assert page.waiting.item(1, 0).text() == "b.mp3"
    assert page.waiting.kept(1, 0, ABOUT) == "No tags in the file"
    assert page.waiting._button(1, 2).text() == "Name it…"
    with qtbot.waitSignal(page.library_requested) as asked:
        page.waiting._button(1, 2).click()
    assert asked.args == ["Box/b.mp3"]
    assert page.filed.rowCount() == 1 and page.filed_list.number.text() == "1"
    assert page.filed_list.title.said == "Filed today" and page.filed.item(0, 1).text()
    assert page.working.rowCount() == 1 and page.working.item(0, 0).text() == "Morning"
    assert page.working.item(0, 1).text() == "Identifying songs"


def test_finishing_does_not_claim_that_any_player_is_configured():
    from beatneat.ui.inbox_page import _stage

    assert _stage({"state": "working", "step": "file"}) == "Finishing up"


def test_inbox_strip_uses_only_this_check(qtbot):
    from beatneat.ui.activity_strip import StripStatusLabel
    from beatneat.ui.inbox_progress import InboxStrip

    status = StripStatusLabel("Ready")
    qtbot.addWidget(status)
    status.setProperty("initialReady", True)
    status.show()
    strip = InboxStrip(status)
    qtbot.addWidget(strip)
    strip.update_run({"filed": 19, "total": 46, "waits": 5, "done": 30})
    assert strip.label.text() == "Inbox: 19 of 41 songs filed"
    assert strip.waits.text() == "5 wait for you"
    assert (strip.bar.value(), strip.bar.maximum()) == (19, 41)
    assert status.isHidden()
    status.setText("Check a folder")
    strip.update_run({"filed": 20, "total": 46, "waits": 5})
    assert not status.isHidden()
    strip.update_run({})
    assert strip.isHidden()


@pytest.mark.parametrize("language", ["en", "de"])
def test_wider_dialog_keeps_the_warning_in_view(qtbot, language):
    from PySide6.QtWidgets import QWidget
    from tests.ui.inbox_pages import INBOX, PREVIEW

    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui.inbox_look import Amber

    with using_catalog(load_catalog(language)):
        host = QWidget()
        qtbot.addWidget(host)
        host.resize(1080, 700)
        host.setStyleSheet(stylesheet_for_theme("light", "medium"))
        preview = replace(PREVIEW, new=(Wider("copies", "ask", "better"),))
        dialog = PermissionDialog(Example(), INBOX, preview, host)
        dialog.show()
        qtbot.waitExposed(dialog)
        warning = dialog.findChild(Amber)
        view = dialog.view.viewport()
        assert warning.mapTo(view, warning.rect().bottomLeft()).y() < view.height()
        assert dialog.confirm.isVisible() and dialog.height() <= host.height()
