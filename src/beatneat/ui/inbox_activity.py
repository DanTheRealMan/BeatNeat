"""The runs of the Inbox in Activity: the chosen one with its songs and its Undo, and the others."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from functools import partial
from pathlib import Path
from types import MappingProxyType
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLabel, QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget

from beatneat.messages import display_date, display_time
from beatneat.ui import messages_inbox as m
from beatneat.ui.add_to_playlist import Service
from beatneat.ui.inbox_icons import Mark
from beatneat.ui.inbox_look import (
    Badge,
    Button,
    Card,
    Columns,
    Parts,
    Plain,
    Sheet,
    Words,
    column,
    joined,
    line,
)
from beatneat.ui.inbox_media import read_covers
from beatneat.ui.inbox_songs import about_of as song_about
from beatneat.ui.inbox_songs import grouped, place_of
from beatneat.ui.inbox_songs import title_of as song_title
from beatneat.ui.inbox_table import COVER, SongTable
from beatneat.ui.messages_inbox_run import INBOX_RUN_MOVED, INBOX_RUN_TOGETHER
from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import TaskRunner

type Row = Mapping[str, Any]


def activity_row(run: Row) -> Row:
    """Keep the original path for Undo. The library path is only for finding the song."""
    states = run["states"]
    songs = run["songs"]
    counts = []
    if states.get("filed"):
        counts.append(m.INBOX_FILED_COUNT(n=states["filed"]))
    if states.get("waits"):
        counts.append(m.INBOX_COUNT_WAITS(n=states["waits"]))
    labels = {
        "filed": m.INBOX_DONE,
        "removed_as_copy": m.INBOX_RECOVERABLE,
        "undone": m.INBOX_UNDONE,
        "working": m.INBOX_WORK,
        "waits": m.INBOX_WAIT,
    }
    for key in ("working", "removed_as_copy", "undone"):
        if states.get(key):
            label = labels[key]()
            if counts:
                label = label[:1].lower() + label[1:]
            counts.append(f"{label} · {states[key]}")
    details: list[Row] = []
    for group in grouped(songs, Path(run["folder"])):
        children: list[Row] = []
        filed = sum(song["state"] == "filed" for song in group)
        for song in group:
            place = place_of(song)
            children.append(
                {
                    "title": song_title(song),
                    "original": song["path"],
                    "about": song_about(dict(song, album_filed=filed, album_total=len(group))),
                    "path": place,
                    "place": place,
                    "changed": song.get("message") or labels.get(song["state"], m.INBOX_UNKNOWN)(),
                }
            )
        if len(group) == 1:
            details.extend(children)
            continue
        first = group[0]
        places = {
            str(Path(child["place"]).parent)
            for song, child in zip(group, children, strict=True)
            if child["place"] and (not filed or song["state"] == "filed")
        }
        changes = Counter(s["state"] for s in group)
        details.append(
            {
                "title": first.get("album") or Path(first["path"]).parent.name,
                "about": song_about(
                    dict(
                        first,
                        songs=len(group),
                        artist=first.get("album_artist") or first.get("artist"),
                    )
                ),
                "place": next(iter(places)) if len(places) == 1 else "",
                "path": next((s["path"] for s in children if s["path"]), ""),
                "changed": m.INBOX_FILED_OF(n=str(filed), total=str(len(group)))
                if filed
                else " · ".join(labels.get(key, m.INBOX_UNKNOWN)() for key in changes),
                "children": children,
            }
        )
    eligible = [s for s in songs if s.get("undo")]
    return dict(
        run,
        title=", ".join(counts) or m.INBOX_HEADING(),
        waits=states.get("waits"),
        albums=details,
        arrivals=songs,
        can_undo=bool(eligible and not run.get("running")),
        songs=[s["path"] for s in eligible if not s.get("shared")],
        undone=bool(songs and states.get("undone") == len(songs)),
        said=INBOX_RUN_TOGETHER()
        if any(s.get("shared") for s in eligible)
        else INBOX_RUN_MOVED()
        if any(s.get("undo_moved") for s in songs)
        else "",
    )


def _left_words(answer: Row) -> str:
    lines = [str(answer.get("message") or "")]
    for song in answer.get("left", ()):
        lines.append(f"{song['path']} · {song.get('message') or m.INBOX_STAYS()}")
    lines.extend(f"{path} · {m.INBOX_LIST_STAYS()}" for path in answer.get("playlist_left", ()))
    for playlist in answer.get("playlists_left") or ():
        lines.append(f"{playlist['path']} · {playlist.get('message') or m.INBOX_LIST_STAYS()}")
    return "\n".join(filter(None, lines))


def _playlist_warnings(answer: Row) -> list[str]:
    from beatneat.ui.inbox_choices import program_name

    lines = [
        m.INBOX_UNCHECKED(program=program_name(program))
        for program in answer.get("playlists_unchecked", ())
    ]
    groups: dict[str, list[Row]] = {}
    for place in answer.get("playlist_entries", ()):
        groups.setdefault(place["program"], []).append(place)
    for program, places in groups.items():
        total = sum(place["count"] for place in places)
        if program == "plex" and total == 1:
            lines.append(
                m.INBOX_PLEX_PLACE(playlist=places[0]["playlist"], song=places[0]["title"])
            )
            continue
        examples = [
            m.INBOX_PLACE_EXAMPLE(playlist=place["playlist"], song=place["title"])
            for place in places[:3]
        ]
        lines.append(
            m.INBOX_PLACES(
                program=program_name(program),
                lists=len({place["playlist_id"] for place in places}),
                entries=total,
                examples=", ".join(examples),
            )
        )
        if program == "plex":
            lines.append(m.INBOX_PLEX_DROPS())
        else:
            lines.append(m.INBOX_PLACES_LEFT())
    return lines


def run_summary(answer: Row) -> str:
    """Name precisely the songs and steps in the writer's single-use preview."""
    names = {
        "repair": m.INBOX_REPAIR,
        "file": m.INBOX_GOES,
        "write": m.INBOX_TAGS,
        "playlist": m.INBOX_LIST,
    }
    lines = [m.INBOX_REVIEW_RUN(), *_playlist_warnings(answer)]
    for item in answer["items"]:
        labels = [names[step]() for step in item["steps"] if step in names]
        lines.append(" · ".join([item["path"], *labels]))
    return "\n".join([*lines, _left_words(answer)]).strip()


def confirm_list(parent: QWidget, title: str, summary: str) -> bool:
    if len(summary) > 650 or summary.count("\n") > 10:
        sheet = Sheet(parent, title)
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        details.setAccessibleName(title)
        details.setPlainText(summary)
        details.setMinimumHeight(240)
        sheet.main.addWidget(details)
        cancel = Button(m.INBOX_NOT_NOW(), sheet.reject)
        cancel.setDefault(True)
        sheet.foot.add(cancel, Button(title, sheet.accept, kind="write"))
        cancel.setFocus()
        return bool(sheet.exec())
    confirm = show_notice("box", parent)
    confirm.setTextFormat(Qt.TextFormat.PlainText)
    confirm.setText(summary)
    confirm.setWindowTitle(title)
    confirm.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    confirm.setDefaultButton(QMessageBox.StandardButton.No)
    return confirm.exec() == QMessageBox.StandardButton.Yes


def _when(run: Row) -> str:
    text = str(run.get("when") or "")
    try:
        moment = datetime.fromisoformat(text).astimezone()
    except ValueError:
        return text
    return f"{display_date(moment.date())} {display_time(moment)}"


def title_of(run: Row) -> str:
    return str(run.get("title") or run.get("summary") or run["run_id"])


def _mark_of(run: Row) -> str:
    """The icon before a run."""

    if "addition_id" in run:
        return "playlist"
    kinds = {"copy": "copies", "away": "warning", "permission": "permission"}
    return kinds.get(str(run.get("kind")), "arrive")


def about_of(run: Row) -> str:
    """The line below a run: its folder and who asked for it, or what it was."""

    if run.get("about"):
        return str(run["about"])
    if run.get("folder"):
        return str(run["folder"])
    return str(run["summary"]) if run.get("title") and run.get("summary") else ""


class InboxActivity(QWidget):
    """One row per run. Neither Undo starts until its fresh preview has been confirmed."""

    UNDO_ROUTES = MappingProxyType(
        {
            "run_id": "library.intake.undo",
            "addition_id": "playlists.songs.add.undo",
        }
    )

    def __init__(
        self,
        runs: Sequence[Row],
        service: Service,
        parent: QWidget | None = None,
        *,
        writable: Callable[[], bool] = lambda: True,
    ) -> None:
        super().__init__(parent)
        self.setProperty("inboxPlain", True)
        self.setAccessibleName(m.INBOX_HEADING())
        self.service = service
        self._writable = writable
        self.runner = TaskRunner(self)
        self.runner.succeeded.connect(self._result)
        self.runner.failed.connect(self._error)
        self._covers = TaskRunner(self, asked=False)
        self._covers.succeeded.connect(self._show_covers)
        self.runs = list({r["run_id"]: r for r in runs}.values())
        # The run that stands open.
        self._at = 0
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(14)
        box.addWidget(self._opened())
        self.note = Words("", "strong")
        self.note.hide()
        box.addWidget(self.note)
        self.table = SongTable(
            m.INBOX_HEADING(),
            (m.INBOX_RUN(), m.INBOX_SONGS_HEAD(), m.INBOX_STATE()),
            (-122, 1, 0),
            head=False,
            rows=12,
            pad=16,
        )
        for index, run in enumerate(self.runs):
            cells = ((_when(run), "", "soft"), (title_of(run), about_of(run), "run"), ("",) * 3)
            self.table.add(cells, _mark_of(run))
            self._state(index)
        self.others = Card("", (1, 1, 1, 1), 0)
        self.others.column.addWidget(self.table)
        box.addWidget(self.others)
        box.addStretch(1)
        self.table.itemSelectionChanged.connect(self._selected)
        self._selected()

    def _opened(self) -> Card:
        """The chosen run: what it did, its songs and the two ways back."""

        self.card = Card("chosen", (15, 12, 15, 14), 12)
        self.when = Words("", "soft")
        self.mark = Mark("arrive", 18, "text")
        self.title = Words("", "strong")
        self.about = Words("", "hint")
        self.waits = Badge("", "accent")
        self.done = Badge(m.INBOX_FINISHED(), "ok", "check")
        head = Parts(
            Columns(110, 20, 1),  # as the columns of the runs below
            self.when,
            self.mark,
            Plain(line(Plain(column(self.title, self.about, spacing=1)), 1, self.waits, self.done)),
            spacing=12,
        )
        self.card.column.addLayout(head)
        self.said = Words("", "large")
        self.albums = SongTable(
            m.INBOX_SONGS_HEAD(),
            (m.INBOX_SONGS_HEAD(), m.INBOX_NOW_IN(), m.INBOX_CHANGED(), ""),
            (4, 4, 3, 0),
        )
        from beatneat.ui.page_controls import PageControls

        self.pages = PageControls()
        self.pages.page_requested.connect(self._songs_page)
        self.pages.hide()
        for control in (
            *self.pages.findChildren(QComboBox),
            *self.pages.findChildren(QLabel, "pageControlsSizeLabel"),
        ):
            control.hide()
        self.frame = Card("", (1, 1, 1, 1), 0)
        self.frame.column.addWidget(self.albums)
        self.frame.column.addWidget(self.pages)
        back = Card("write", (14, 10, 14, 10), 10)
        self.undo_title = Words(m.INBOX_UNDO_ALL(), "strong")
        self.undo_words = Words("", "soft")
        self.undo = Button(m.INBOX_UNDO(), self._preview, kind="write")
        self.undo.setAccessibleName(m.INBOX_UNDO_ALL())
        back.column.addLayout(
            Parts(
                Columns(20, 1, 0),
                Mark("undo", 18, "text"),
                Plain(column(self.undo_title, self.undo_words, spacing=2)),
                self.undo,
                spacing=12,
            )
        )
        self.back = back
        self._expanded: Row | None = None
        self._visible: list[Row] = []
        self.albums.cellActivated.connect(self._activate)
        inner = Plain(column(self.said, self.frame, self.back, spacing=12))
        self.inner = Parts(Columns(142, 1), Plain(), inner, spacing=0, least=1100)
        self.card.column.addLayout(self.inner)
        return self.card

    def _state(self, index: int) -> None:
        """The end of a run's row: its Undo, or what became of it."""

        run = self.runs[index]
        if run.get("can_undo") is True and self._writable():
            button = Button(m.INBOX_UNDO_MORE(), partial(self._open_and_undo, index), size="small")
            button.setAccessibleName(f"{m.INBOX_UNDO_MORE()} · {title_of(run)}")
            self.table.set_button(index, 2, button)
            return
        badge: Badge | None = None
        if state := str(run.get("state") or ""):
            badge = Badge(state)
        elif run.get("undone"):
            badge = Badge(m.INBOX_UNDONE())
        self.table.set_widget(index, 2, badge, right=True)

    def _open_and_undo(self, index: int) -> None:
        self.table.setCurrentCell(index, 0)
        self._preview()

    def _selected(self) -> None:
        if (chosen := self.table.currentRow()) >= 0:
            self._at = chosen
        self._show(self._at)

    def _show(self, opened: int) -> None:
        """The chosen run stands open above the others: at first the newest one."""

        self.card.setVisible(bool(self.runs))
        for row in range(self.table.rowCount()):
            self.table.setRowHidden(row, row == opened)
        self.others.setVisible(self.table.rowCount() > 1)
        self.table.updateGeometry()
        if not self.runs:
            return
        run = self.runs[opened]
        addition = "addition_id" in run
        self.when.say(_when(run))
        self.mark.show_mark(_mark_of(run), "text")
        self.title.say(title_of(run))
        self.about.say(about_of(run))
        self.about.setVisible(bool(about_of(run)))
        waits = run.get("waits")
        self.waits.setVisible(bool(waits))
        if waits:
            self.waits.setText(m.INBOX_WAITS_BADGE(n=int(waits)))
        self.done.setVisible(
            not run.get("running") and not run.get("states", {}).get("working") and not waits
        )
        self.done.show_state(
            *(
                (m.INBOX_UNDONE(), "", "")
                if run.get("undone")
                else (m.INBOX_FINISHED(), "ok", "check")
            )
        )
        said = str(run.get("said") or "")
        self.said.say(said)
        self.said.setVisible(bool(said))
        self._albums(run)
        songs = run.get("songs", ())
        count = len(songs)
        self.undo.setText(
            m.INBOX_UNDO_SONGS(n=count) if count and "states" not in run else m.INBOX_UNDO_MORE()
        )
        until = str(run.get("undo_until") or "")
        words = m.INBOX_UNDO_ADDED() if addition else m.INBOX_UNDO_WORDS()
        self.undo_words.say(joined(words, m.INBOX_UNDO_UNTIL(day=until) if until else ""))
        self.back.setVisible(run.get("can_undo") is True and self._writable())

    def _activate(self, row: int, _column: int) -> None:
        if 0 <= row < len(self._visible) and "children" in self._visible[row]:
            self._toggle(self._visible[row])

    def _toggle(self, album: Row) -> None:
        self._expanded = None if self._expanded is album else album
        run = self.runs[self._at]
        index = next(i for i, item in enumerate(run["albums"]) if item is album)
        self._albums(run, index // 100)
        self.albums.focus_button(index % 100, 3)

    def _songs_page(self, index: int) -> None:
        self._albums(self.runs[self._at], index)

    def _albums(self, run: Row, index: int = 0) -> None:
        self.albums.setRowCount(0)
        paths = set(run.get("songs", ()))
        rows: list[Row] = []
        for item in run.get("albums") or _songs(run):
            rows.append(item)
            if self._expanded is not None and item is self._expanded:
                rows.extend(item["children"])
        valid = run.get("can_undo") is True and self._writable()
        self.undo.setEnabled(valid)
        self.pages.setVisible(len(rows) > 100)
        self.pages.set_state(index, 100, len(rows))
        rows = self._visible = rows[index * 100 : index * 100 + 100]
        for album in rows:
            title = str(album["title"])
            row = self.albums.add(
                (
                    (title, str(album.get("about", "")), "song"),
                    (str(album.get("place", "")), "", "mono"),
                    (str(album.get("changed", "")), "", "soft"),
                    ("", "", ""),
                ),
                album.get("cover"),
            )
            self.albums.keep(row, 0, Qt.ItemDataRole.UserRole, str(album.get("path", "")))
            original = album.get("original")
            if "children" in album:
                caption = (
                    m.INBOX_HIDE_SONGS()
                    if self._expanded is album
                    else m.INBOX_SHOW_SONGS(n=len(album["children"]))
                )
                button = Button(caption, partial(self._toggle, album), size="small")
            elif valid and "addition_id" not in run and original and original in paths:
                button = Button(m.INBOX_UNDO_MORE(), partial(self._preview, original), size="small")
            else:
                continue
            button.setAccessibleName(f"{button.text()} · {title}")
            self.albums.set_button(row, 3, button)
        self.frame.setVisible(bool(rows))
        self.albums.fit()
        covers = [str(album["path"]) for album in rows[:40] if album.get("path")]
        if covers:
            self._covers.replace_when_idle(partial(self._read_covers, covers))

    def _read_covers(self, paths: list[str]) -> None:
        self._covers.start("covers", lambda _progress: read_covers(paths))

    def _show_covers(self, _phase: str, found: Mapping[str, object]) -> None:
        for row in range(self.albums.rowCount()):
            cover = found.get(str(self.albums.kept(row, 0, Qt.ItemDataRole.UserRole)))
            if cover is not None:
                self.albums.keep(row, 0, COVER, cover)

    def _preview(self, song: str | None = None) -> None:
        i = self._at if self.runs else -1
        if i < 0 or self.runs[i].get("can_undo") is not True or not self._writable():
            self._say(m.INBOX_UNAVAILABLE())
            return
        run = self.runs[i]
        key = "addition_id" if "addition_id" in run else "run_id"
        self._undo_index = i
        self._song_path = song
        self._operation = self.UNDO_ROUTES[key]
        args = {key: run[key]}
        if song is not None:
            if key != "run_id" or not song or song not in run.get("songs", ()):
                self._say(m.INBOX_UNAVAILABLE())
                return
            args["song"] = song
        self.setEnabled(False)
        service = self.service
        operation = self._operation + ".preview"
        self.runner.start("undo", lambda progress: service().invoke(operation, args))

    def _say(self, text: str) -> None:
        self.note.say(text)
        self.note.setVisible(bool(text))

    def _error(self, phase: str, reason: str) -> None:
        self.setEnabled(True)
        self._say(m.INBOX_RECHECK() if phase == "execute" else m.INBOX_UNAVAILABLE())
        self.table.setCurrentCell(-1, -1)

    def _result(self, phase: str, answer: Row) -> None:
        self.setEnabled(True)
        self.table.setCurrentCell(-1, -1)
        if phase == "execute":
            if answer.get("status") != "undone" or _left_words(answer):
                self.runs[self._undo_index] = dict(self.runs[self._undo_index], can_undo=False)
                self._state(self._undo_index)
                self._say(_left_words(answer) or m.INBOX_RECHECK())
            elif self.runs[self._undo_index].get("arrivals"):
                run = self.runs[self._undo_index]
                arrivals = [
                    dict(
                        song,
                        state="undone",
                        undo=False,
                        library_path=None,
                        current_path=None,
                        message="",
                    )
                    if song.get("undo") and self._song_path in (None, song["path"])
                    else song
                    for song in run["arrivals"]
                ]
                states = Counter(song["state"] for song in arrivals)
                updated = activity_row(dict(run, songs=arrivals, states=states))
                self.runs[self._undo_index] = updated
                if (heading := self.table.item(self._undo_index, 1)) is not None:
                    heading.setText(title_of(updated))
                self._state(self._undo_index)
                self._say(m.INBOX_UNDONE())
            elif self._song_path is not None:
                run = self.runs[self._undo_index]
                remaining = tuple(p for p in run.get("songs", ()) if p != self._song_path)
                self.runs[self._undo_index] = dict(
                    run,
                    albums=run.get("albums") or _songs(run),
                    songs=remaining,
                    can_undo=bool(remaining),
                )
                self._say(f"{Path(self._song_path).name} · {m.INBOX_UNDONE()}")
            else:
                self.runs[self._undo_index] = dict(
                    self.runs[self._undo_index], can_undo=False, undone=True
                )
                self._state(self._undo_index)
                self._say(f"{title_of(self.runs[self._undo_index])} · {m.INBOX_UNDONE()}")

            self._selected()
            return
        token = answer.get("confirmation_id")
        playlist = self._operation == self.UNDO_ROUTES["addition_id"]
        if (
            not self._writable()
            or not isinstance(token, str)
            or not token.strip()
            or answer.get("problem")
            or answer.get("can_undo", True) is not True
            or answer.get("status") != "ready"
            or (not playlist and not answer.get("items"))
        ):
            self._say(_left_words(answer) or m.INBOX_UNAVAILABLE())
            return
        if playlist:
            summary = m.INBOX_UNDO_COUNT(
                remove=str(answer["remove"]), restore=str(answer["restore"])
            )
        else:
            summary = run_summary(answer)
        if confirm_list(self, m.INBOX_UNDO(), summary):
            if not self._writable():
                self._say(m.INBOX_UNAVAILABLE())
                return
            self.setEnabled(False)
            service = self.service
            operation = self._operation + ".execute"
            self.runner.start(
                "execute", lambda progress: service().invoke(operation, {"confirmation_id": token})
            )


def _songs(run: Row) -> list[Row]:
    """An older preview may give only the paths."""

    return [
        {"title": Path(path).name, "place": path, "path": path, "original": path}
        for path in run.get("songs", ())
    ]


__all__ = ["InboxActivity"]
