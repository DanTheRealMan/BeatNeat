"""A cancellable read. Only an explicit request hands a draft to the existing editor."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Sequence
from html import escape
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Any

from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.player_albums import FACTS, PLEX_LOCAL
from beatneat.ui import messages_albums as msg
from beatneat.ui import messages_pages as labels
from beatneat.ui import review_messages as shared
from beatneat.ui.action_availability import report_blocker
from beatneat.ui.audio_progress import run_line
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tools_list import list_words

# Keep the value of each song when there is no single old value.
type Suggestion = tuple[str, tuple[str, ...] | dict[int, tuple[str, ...]], str]
type Selection = tuple[tuple[tuple[int, Path], ...], Suggestion]
_FIELDS = {
    "album": labels.LIBRARY_EDIT_ALBUM,
    "artist": labels.LIBRARY_EDIT_ARTIST,
    "album_artist": labels.LIBRARY_EDIT_ALBUM_ARTIST,
    "date": msg.SPLIT_DATE,
    "disc": msg.SPLIT_DISC,
    "folder": msg.SPLIT_FOLDER,
    "format": msg.SPLIT_FORMAT,
    "version": msg.SPLIT_VERSION,
    "release_type": msg.SPLIT_RELEASE_TYPE,
    "release_id": msg.SPLIT_ALBUM_ID,
    "artist_id": msg.SPLIT_ARTIST_ID,
    "album_sort": msg.SPLIT_ALBUM_SORT,
    "album_artist_sort": msg.SPLIT_ALBUM_ARTIST_SORT,
    "compilation": msg.SPLIT_COMPILATION,
    "number": msg.WHY_SPLIT_NUMBER,
}
_SAME = {
    "folder": msg.SPLIT_SAME_FOLDER,
    "album": msg.SPLIT_SAME_ALBUM,
    "album_artist": msg.SPLIT_SAME_OWNER,
    "release_id": msg.SPLIT_SAME_RELEASE,
    "version": msg.SPLIT_SAME_VERSION,
    "compilation": msg.SPLIT_SAME_COMPILATION,
    "number": msg.SPLIT_SAME_NUMBER,
}
# Another value, none, one where the others have none, and no common value.
_REASONS = {
    "album_artist": (
        msg.SPLIT_REASON_OWNER_OTHER,
        msg.SPLIT_REASON_OWNER_NONE,
        msg.SPLIT_REASON_OWNER_ONLY,
        msg.SPLIT_REASON_OWNER_MIXED,
    ),
    "artist": (
        msg.SPLIT_REASON_ARTIST_OTHER,
        msg.SPLIT_REASON_ARTIST_NONE,
        msg.SPLIT_REASON_ARTIST_ONLY,
        msg.SPLIT_REASON_ARTIST_MIXED,
    ),
    "release_id": (
        msg.SPLIT_REASON_RELEASE_OTHER,
        msg.SPLIT_REASON_RELEASE_NONE,
        msg.SPLIT_REASON_RELEASE_ONLY,
        msg.SPLIT_REASON_RELEASE_OTHER,
    ),
    "version": (
        msg.SPLIT_REASON_VERSION_OTHER,
        msg.SPLIT_REASON_VERSION_NONE,
        msg.SPLIT_REASON_VERSION_ONLY,
        msg.SPLIT_REASON_VERSION_OTHER,
    ),
}
_LEAVE = {
    "other": msg.SPLIT_OTHER_ALBUM,
    "edition": msg.SPLIT_KEEP,
    "disc": msg.SPLIT_KEEP,
    "copies": msg.SPLIT_COPIES,
}


def _players(players: Sequence[str]) -> str:
    """The players in a sentence. Plex by its settings only where these make a difference."""

    usual, local = "Plex" in players, PLEX_LOCAL in players
    names = [name for name in players if name not in {"Plex", PLEX_LOCAL}]
    if usual and local:
        names.insert(0, "Plex")
    elif usual or local:
        names.insert(0, msg.SPLIT_PLEX_USUAL() if usual else msg.SPLIT_PLEX_LOCAL())
    return escape(list_words(names))


def _reason(fact: str, here: set[str | None], there: set[str | None], count: int) -> str:
    if fact == "folder":
        return msg.SPLIT_REASON_FOLDER(n=count)
    if fact == "album":
        return msg.SPLIT_REASON_ALBUM(n=count)
    if fact == "compilation":
        marked = msg.SPLIT_REASON_COMPILATION if any(here) else msg.SPLIT_REASON_NO_COMPILATION
        return marked(n=count)
    if fact == "number":
        numbered = msg.SPLIT_REASON_NUMBER if any(here) else msg.SPLIT_REASON_NUMBER_NONE
        return numbered(n=count)
    other, none, only, mixed = _REASONS[fact]
    if here == {None}:
        return none(n=count)
    if there == {None}:
        return only(n=count)
    return (mixed if here & there or (None in here and count > 1) else other)(n=count)


def _value(value: str | None) -> str:
    if not value:
        return escape(msg.SPLIT_MISSING())

    def mark(i: int, c: str) -> str:
        if unicodedata.category(c) in {"Cf", "Cc"}:
            return "◇"
        if c.isspace() and (c != " " or i in (0, len(value) - 1) or value[i - 1].isspace()):
            return "␣"
        return c

    return escape(
        "".join(mark(i, c) for i, c in enumerate(value[:256])) + ("…" if len(value) > 256 else "")
    )


def _some(values: set[str | None]) -> str:
    """Up to four values of one side."""

    texts = sorted(values, key=lambda value: (value is None, value or ""))
    return "<br>".join([_value(text) for text in texts[:4]] + ["…"] * (len(texts) > 4))


def report_html(result: dict[str, Any], writable: bool) -> str:
    if result["limited"]:
        return f"<p>{msg.SPLIT_LIMIT()}</p>"
    numbers = {song["id"]: i for i, song in enumerate(result["songs"], 1)}
    songs = {
        song["id"]: f"{numbers[song['id']]}. {_value(song['title'])}" for song in result["songs"]
    }

    def listed(ids: Sequence[int]) -> str:
        if len(songs) <= 24:
            return " &nbsp; · &nbsp; ".join(songs[k] for k in ids)
        runs: list[list[int]] = []
        for number in sorted(numbers[k] for k in ids):
            if runs and number == runs[-1][-1] + 1:
                runs[-1] = [runs[-1][0], number]
            else:
                runs.append([number])
        return ", ".join("-".join(str(number) for number in run) for run in runs)

    parts = []
    if result["away"]:
        parts.append(escape(msg.SPLIT_AWAY(drives=", ".join(result["away"]))))
    if result["saved"]:
        parts.append(f"{msg.SPLIT_SAVED()}<br>{listed(result['saved'])}")
    if result["changed"]:
        files = [f"{_value(song['file'])} · {_value(song['album'])}" for song in result["changed"]]
        parts.append(msg.WHY_SPLIT_CHANGED() + "<br>" + "<br>".join(files))
    if ambiguous := result.get("ambiguous"):
        parts.append(f"{msg.SPLIT_AMBIGUOUS()}<br>{listed(ambiguous)}")
    incomplete = result["saved"] or result["changed"] or ambiguous or result["away"]
    if len(songs) < 2:
        return "".join(f"<p>{part}</p>" for part in (msg.SPLIT_FEW(), *parts))
    if result["hidden"]:
        parts.append(msg.SPLIT_HIDDEN())
    values: dict[str, dict[int, str | None]] = {
        item["field"]: {key: group["value"] for group in item["groups"] for key in group["ids"]}
        for item in result["differences"]
    }

    def side(field: str, ids: Sequence[int]) -> set[str | None]:
        if field == "number":
            # Only the numbers that are there twice are listed.
            return {song["track"] for song in result["songs"] if song["id"] in ids}
        return {values[field][key] for key in ids if key in values[field]}

    for block in result["splits"]:
        here, there = block["songs"], block["beside"]
        reasons = [
            fact for fact in FACTS if any(fact in shown["reasons"] for shown in block["shown"])
        ]
        said = {
            fact: _reason(fact, side(fact, here), side(fact, there), len(here)) for fact in reasons
        }
        parts.append(
            "<br>".join(
                f"<b>{sentence}</b>"
                for shown in block["shown"]
                for sentence in (
                    msg.SPLIT_SHOWN(
                        n=len({"Plex" if p == PLEX_LOCAL else p for p in shown["players"]}),
                        players=_players(shown["players"]),
                        times=shown["albums"],
                        songs=msg.SPLIT_THESE(n=len(here)),
                        reasons=list_words([said[fact] for fact in shown["reasons"]]),
                    ),
                )
            )
        )
        rows = [("", f"<b>{msg.SPLIT_SIDE(n=len(here))}</b>", f"<b>{msg.SPLIT_OTHERS()}</b>")]
        rows.append((msg.WHY_SPLIT_SONGS(), listed(here), listed(there)))
        for fact in reasons:
            if fact not in {"number", "compilation"}:
                rows.append((_FIELDS[fact](), _some(side(fact, here)), _some(side(fact, there))))
        cells = "".join(
            "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows
        )
        parts.append(f"<table cellspacing='0' cellpadding='4'>{cells}</table>")
        if block["leave"]:
            parts.append(_LEAVE[block["leave"]]())
        if block["cures"]:
            lines = [
                msg.SPLIT_CURE(
                    players=_players(cure["players"]),
                    same=list_words([_SAME[fact]() for fact in cure["same"]]),
                )
                for cure in block["cures"]
            ]
            parts.append("<br>".join(f"• {line}" for line in lines))
    if not result["splits"]:
        if not incomplete:
            parts.append(f"<b>{msg.SPLIT_NONE()}</b>")
            if result["differences"]:
                parts.append(f"<b>{msg.SPLIT_NO_PLAYER()}</b>")
        for item in result["differences"]:
            groups = [f"{_value(g['value'])} &nbsp; {listed(g['ids'])}" for g in item["groups"]]
            parts.append(f"<b>{_FIELDS[item['field']]()}</b><br>" + "<br>".join(groups))
    if result["suggestion"]:
        change = result["suggestion"]
        offer = (
            msg.SPLIT_SUGGEST_OWNER
            if change["field"] == "album_artist"
            else msg.SPLIT_SUGGEST_ALBUM
        )
        named = [track["inventory_id"] for track in change["tracks"]]
        text = offer(
            n=len(named), name=_value(change["value"]), players=_players(change["players"])
        )
        parts.append(f"<b>{text}</b><br>" + listed(named))
        if not writable:
            parts.append(msg.SPLIT_READ_ONLY())
    if result["plex"]:
        parts.append(
            f"<b>{msg.SPLIT_SEEN()}</b><br>" + "<br>".join(listed(g) for g in result["plex"])
        )
    parts.append("<br>".join(f"{songs[s['id']]} · {_value(s['file'])}" for s in result["songs"]))
    return "".join(p if p.startswith("<table") else f"<p>{p}</p>" for p in parts)


def _help(widget: QWidget, name: str, tip: str) -> None:
    widget.setAccessibleName(name)
    widget.setToolTip(tip)
    widget.setAccessibleDescription(tip)


class WhySplitDialog(QDialog):
    def __init__(
        self,
        title: str,
        compare: Callable[..., dict[str, Any]],
        writable: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("whySplitDialog")
        self.setWindowTitle(msg.WHY_SPLIT_TITLE())
        self.resize(740, min(660, self.screen().availableGeometry().height() - 60))
        self.selection: Selection | None = None
        self._offer: Selection | None = None
        self._compare = compare
        self._writable = writable
        self._runner = TaskRunner(self)
        self._cancel = Event()
        self._runner.succeeded.connect(self._ready)
        self._runner.failed.connect(self._failed)
        self._runner.progress.connect(self._progress)
        self._runner.busy_changed.connect(self._busy)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        heading = QLabel(msg.WHY_SPLIT_TITLE(), self)
        font = heading.font()
        font.setBold(True)
        font.setPointSizeF(max(13.0, font.pointSizeF() + 3))
        heading.setFont(font)
        layout.addWidget(heading)
        tip = QLabel(msg.SPLIT_TIP(), self)
        tip.setWordWrap(True)
        layout.addWidget(tip)
        line = QHBoxLayout()
        self.search = QLineEdit(self)
        enable_search_clear(self.search)
        self.search.setMaxLength(512)
        self.search.setPlaceholderText(msg.SPLIT_SEARCH())
        _help(self.search, labels.LIBRARY_EDIT_ALBUM(), msg.SPLIT_SEARCH())
        self.search.setText(title if len(title) <= 512 else "")
        self.check = QPushButton(msg.SPLIT_CHECK(), self)
        _help(self.check, self.check.text(), msg.SPLIT_TIP())
        self.check.setDefault(True)
        self.check.clicked.connect(self._start)
        self.search.textChanged.connect(self._reset)
        line.addWidget(self.search, 1)
        line.addWidget(self.check)
        layout.addLayout(line)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)
        self.bar = QProgressBar(self)
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName(msg.SPLIT_READING())
        self.bar.hide()
        layout.addWidget(self.bar)
        self.report = QTextBrowser(self)
        self.report.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        _help(self.report, msg.WHY_SPLIT_TITLE(), msg.SPLIT_TIP())
        layout.addWidget(self.report, 1)
        actions = QHBoxLayout()
        self.preview = QPushButton(msg.SPLIT_PREVIEW(), self)
        _help(self.preview, self.preview.text(), msg.SPLIT_PREVIEW_TIP())
        self.preview.setAutoDefault(False)
        self.preview.clicked.connect(self._review)
        actions.addWidget(self.preview)
        actions.addStretch()
        self.dismiss = QPushButton(shared.CLOSE(), self)
        _help(self.dismiss, self.dismiss.text(), msg.SPLIT_CLOSE_TIP())
        self.dismiss.clicked.connect(self.reject)
        actions.addWidget(self.dismiss)
        layout.addLayout(actions)
        for widget in (self.check, self.dismiss, self.preview, self.search):
            widget.setMinimumHeight(30)
        self._reset()
        if self.check.isEnabled():
            self._start()

    def _reset(self) -> None:
        self._offer = None
        self.preview.setEnabled(False)
        self.preview.hide()
        self.report.clear()
        self.check.setEnabled(bool(self.search.text().strip()) and not self._runner.busy)

    def _busy(self, busy: bool) -> None:
        self.check.setEnabled(not busy and bool(self.search.text().strip()))
        self.search.setReadOnly(busy)
        self.bar.setVisible(busy)
        self.status.setVisible(busy)
        self.dismiss.setText(shared.CANCEL() if busy else shared.CLOSE())
        self.dismiss.setAccessibleName(self.dismiss.text())

    def _start(self) -> None:
        reason = msg.SPLIT_BUSY() if self._runner.busy else ""
        if report_blocker(reason, self.status.setText):
            return
        self._reset()
        self._stage, self._started = "", monotonic()
        self.bar.setRange(0, 0)
        self.status.setText(msg.SPLIT_READING())
        title, compare, cancel = self.search.text(), self._compare, self._cancel
        self._runner.start(
            "compare", lambda progress: compare(title, progress=progress, cancel=cancel)
        )

    def _progress(self, phase: str, done: int, total: int, stage: str) -> None:
        if stage != self._stage:
            self._stage, self._started = stage, monotonic()
        if not total:
            return
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        left = (monotonic() - self._started) * (total - done) / done if done else None
        reading = msg.SPLIT_READING_SONGS if stage == "songs" else msg.SPLIT_READING
        self.status.setText(f"{reading()} {run_line(done, total, unit='songs', eta_seconds=left)}")

    def _failed(self, phase: str, message: str) -> None:
        self.report.setPlainText(msg.SPLIT_FAIL())

    def _ready(self, phase: str, result: dict[str, Any]) -> None:
        if result["title"] != self.search.text():
            return
        self.report.setHtml(report_html(result, self._writable))
        if (change := result["suggestion"]) and self._writable:
            was = change["was"]
            before: tuple[str, ...] | dict[int, tuple[str, ...]]
            if len(was) > 1:
                before = {
                    track["inventory_id"]: () if text is None else (text,)
                    for track, text in zip(change["tracks"], change["previous"], strict=True)
                }
            else:
                before = tuple(text for text in was if text is not None)
            self._offer = (
                tuple((r["inventory_id"], Path(r["path"])) for r in change["tracks"]),
                (change["field"], before, change["value"]),
            )
            self.preview.setEnabled(True)
            self.preview.show()

    def _review(self) -> None:
        if self._offer:
            self.selection = self._offer
            self.accept()

    def done(self, result: int) -> None:
        self._cancel.set()
        self._runner.leave_read()
        super().done(result)
