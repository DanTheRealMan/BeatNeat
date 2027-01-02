"""The two pages that a waiting song opens: which copy stays, and which song it is.

Both stand in the place of the Inbox. What an answer does stays with the service: without its
words for the chosen answer the button that writes stays off.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextvars import copy_context
from functools import partial
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QWidget

from beatneat.domain.inbox import InboxChoices
from beatneat.messages import Message, display_number
from beatneat.ui import messages_inbox as m
from beatneat.ui import messages_inbox_run as words
from beatneat.ui.inbox_choices import MenuContext, tag_words
from beatneat.ui.inbox_look import (
    Badge,
    Bar,
    Button,
    Card,
    Choice,
    Columns,
    Parts,
    Pick,
    Plain,
    RadioCards,
    SubPage,
    Tick,
    Words,
    bold,
    clear,
    column,
    joined,
    line,
    mono,
    rule,
    scaled,
    table_row,
)
from beatneat.ui.inbox_media import Cover, Meter, Wave, read_covers
from beatneat.ui.inbox_table import SongTable
from beatneat.ui.service_task import TaskRunner

type Row = Mapping[str, Any]
type Media = tuple[Row, Row, Row, Mapping[str, tuple[int, int]]]

# The service names the facts of a file in English; these are their words on the page.
FACTS: Final[dict[str, Message]] = {
    "Format": m.INBOX_FACT_FORMAT,
    "Size": m.INBOX_FACT_SIZE,
    "Length": m.INBOX_DURATION,
    "Tags": m.INBOX_FACT_TAGS,
    "Cover": m.INBOX_FACT_COVER,
    "Rating, plays": m.INBOX_FACT_RATING,
    "Playlists": m.INBOX_FACT_LISTS,
    "Folder": m.INBOX_FOLDER,
}


def _rating(side: Row) -> str:
    from beatneat.ui.duplicates_presenter import plays, stars

    def history(rating: object, count: object) -> str:
        values = [stars(rating)] if rating is not None else []
        if count is not None:
            values.append(plays(count))
        return ", ".join(values)

    file = history(side.get("file_rating"), side.get("file_plays"))
    saved = history(side.get("rating"), side.get("plays"))
    if not saved:
        return file or m.INBOX_FACT_NOT_SET()
    library = m.INBOX_FACT_HISTORY(facts=saved)
    return f"{m.INBOX_FACT_FILE(facts=file)}\n{library}" if file else library


def _facts(side: Row, pixels: tuple[int, int] | None) -> dict[str, str]:
    from beatneat.ui.duplicate_details import megabytes
    from beatneat.ui.duplicates_presenter import length_text, tags_text
    from beatneat.ui.review_messages import DUP_PROOF_PLAYLISTS
    from beatneat.ui.window_text import format_duration

    unknown = m.INBOX_FACT_NOT_CHECKED()
    values = dict.fromkeys(FACTS, unknown)
    if side.get("size_bytes") is not None:
        values["Size"] = megabytes(side["size_bytes"])
    if pixels:
        values["Cover"] = f"{pixels[0]} x {pixels[1]}"
    if not side.get("format"):
        values["Format"] = m.INBOX_FACT_UNREADABLE()
        return values
    audio = [side["format"]]
    if side.get("lossless"):
        audio.append(m.INBOX_LOSSLESS())
    elif rate := side.get("bitrate_kbps"):
        audio.append(m.INBOX_FACT_RATE(rate=display_number(rate)))
    values["Format"] = ", ".join(audio)
    values["Length"] = length_text(
        side, lambda seconds: format_duration(seconds, "minutes_seconds")
    )
    values["Tags"] = tags_text(side["tags"])
    if not pixels:
        values["Cover"] = m.INBOX_NOTHING()
    values["Rating, plays"] = _rating(side)
    lists = list(side.get("playlists", ()))
    if count := side.get("playlist_count"):
        lists.append(f"Plex · {DUP_PROOF_PLAYLISTS(n=count)}")
    if "playlists" not in side or side.get("incomplete"):
        lists.append(unknown)
    values["Playlists"] = ", ".join(lists) or m.INBOX_NOTHING()
    return values


def _listen(ctx: MenuContext | None, path: object, title: str) -> Button | None:
    if ctx is None or ctx.play is None or not path:
        return None
    button = Button(m.INBOX_PLAY(), partial(ctx.play, (Path(str(path)),)), mark="play")
    button.setAccessibleName(f"{m.INBOX_PLAY()} · {title}")
    return button


class Compare(SubPage):
    """The tags choice belongs to this comparison, never to the folder."""

    def __init__(
        self,
        item: Row,
        c: InboxChoices,
        ctx: MenuContext,
        parent: QWidget | None = None,
        decide: Callable[[str, str], bool | str] | None = None,
        *,
        always: Callable[[], object] | None = None,
        proposal: Callable[[], object] | None = None,
        service: Callable[[], Any] | None = None,
    ) -> None:
        title = str(item.get("title") or item["path"])
        note = " · ".join(str(part) for part in (title, item.get("artist")) if part)
        super().__init__(m.INBOX_EXISTS(), note, m.INBOX_HEADING())
        if parent is not None:
            self.setParent(parent)
        self._decide = decide
        self._ctx = ctx
        self._api = service if item.get("compare_path") and decide is None else None
        self._reader = TaskRunner(self, asked=False)
        self._preview = TaskRunner(self, asked=False)
        self._preview.succeeded.connect(self._shown)
        self._preview.failed.connect(self._failed)
        self._send = TaskRunner(self)
        self._send.succeeded.connect(self._sent)
        self._send.failed.connect(self._failed)
        self._confirmation = ""
        self._item = item
        self._paths = tuple(str(item[key]) for key in ("path", "library_path") if item.get(key))
        if ctx.play is not None and len(self._paths) == 2:
            turn = tuple(Path(path) for path in self._paths)
            both = Button(m.INBOX_PLAY_BOTH(), partial(ctx.play, turn), mark="swap")
            both.setToolTip(m.INBOX_PLAY_TURN())
            self.heading.add(both)
        self.sides: dict[str, Card] = {}
        self.covers: dict[str, Cover] = {}
        self.waves: dict[str, Wave] = {}
        self._values: dict[str, dict[str, Words]] = {}
        self._badges: dict[str, Badge] = {}
        self._sound = service is not None
        self._reading = (
            self._sound and len(self._paths) == 2 and not (item.get("new") or item.get("old"))
        )
        for key, caption, path in (
            ("new", m.INBOX_INCOMING(), "path"),
            ("old", m.INBOX_LIBRARY(), "library_path"),
        ):
            self.sides[key] = self._side(key, caption, str(item.get(path) or ""), ctx)
        self.main.addLayout(Parts(Columns(1, 1), *self.sides.values(), top=True, least=640))
        self._several = len(item.get("copies") or ()) > 1
        if self._several:
            self.main.addWidget(Words(words.ANSWER_MORE(), "strong"))
            for copy in item["copies"]:
                self.main.addWidget(Words(mono(str(copy))))
        self.main.addLayout(self._answers(c, always if ctx.may_write() else None))
        self.main.addStretch(1)
        bar = Bar("write")
        self.add_bar(bar)
        self.promise = bar
        later = Button(m.INBOX_LATER(), self.reject)
        self.confirm = Button(m.INBOX_GO_ON(), self._confirm, kind="write")
        self.confirm.setEnabled(False)
        if proposal is not None:
            bar.add(Button(words.ANSWER_OPEN(), proposal, kind="quiet"))
        bar.add(later, self.confirm)
        self.picks.changed.connect(lambda _key: self._update())
        self.tags.currentIndexChanged.connect(self._update)
        self._say(m.INBOX_PICK_FIRST())
        self.promise.say(m.INBOX_CONDITIONAL_PICK())
        self._reader.succeeded.connect(self._show_media)
        if service is not None:
            paths = self._paths
            question = None
            if self._reading:
                question = "" if self._several else str(item.get("question") or "")
                self._reader.failed.connect(self._read_failed)
            self._reader.start("media", lambda _progress: _media(service, paths, question))

    def _read_failed(self, _phase: str, _why: str) -> None:
        self._show_media("media", ({}, {}, {}, {}))

    def _show_media(self, _phase: str, found: Media) -> None:
        covers, peaks, comparison, sizes = found
        for path, cover in self.covers.items():
            if path in covers:
                cover.show_cover(covers[path])
        for path, wave in self.waves.items():
            if path in peaks:
                wave.show_peaks(peaks[path])
        if not self._reading:
            return
        for key, name, path in zip(
            ("new", "old"), ("incoming", "library"), self._paths, strict=True
        ):
            side = comparison.get(name, {})
            for fact, value in _facts(side, sizes.get(path)).items():
                if fact != "Folder":
                    self._values[key][fact].say(value)
            badge = self._badges[key]
            if comparison.get("better") == name:
                badge.show_state(m.INBOX_BETTER_SOUND(), "ok")
                self._values[key]["Format"].set_style("ok")
                badge.show()
            elif key == "old" and side.get("since"):
                badge.show_state(m.INBOX_SINCE_YEAR(year=str(side["since"])), "")
                badge.show()
        if old := comparison.get("library", {}).get("format"):
            for key, sentence in (("new", m.INBOX_TAKES), ("both", m.INBOX_BESIDE)):
                card = self.picks.cards[key]
                if card.choice.note:
                    note = sentence(format=old)
                    card.choice = card.choice._replace(note=note)
                    card.note.say(note)
                    card.button.setAccessibleDescription(note)

    def _side(self, key: str, title: str, path: str, ctx: MenuContext) -> Card:
        item = self._item
        card = Card("strong", (16, 14, 16, 14), 12)
        head = line(Words(title, "section"), 1)
        better = set(item.get("better", {}).get(key, ()))
        if self._reading:
            badge = self._badges[key] = Badge()
            head.addWidget(badge)
            badge.hide()
        elif "Format" in better:
            head.addWidget(Badge(m.INBOX_BETTER_SOUND(), "ok"))
        elif key == "old" and item.get("library_since"):
            head.addWidget(Badge(m.INBOX_SINCE_YEAR(year=str(item["library_since"]))))
        card.column.addLayout(head)
        cover = self.covers[path] = Cover(item.get(f"{key}_cover"))
        parts: list[QWidget] = [cover]
        if self._sound or item.get(f"{key}_peaks"):
            wave = self.waves[path] = Wave(item.get(f"{key}_peaks", ()), m.INBOX_WAVE(name=title))
            parts.append(wave)
        play = _listen(ctx, path, title)
        if play is not None:
            parts.append(play)
        shares = (cover.width(), 1, 0)[: len(parts)] if len(parts) > 1 else (1,)
        card.column.addLayout(Parts(Columns(*shares), *parts, spacing=12))
        facts = Card("plain", (0, 0, 0, 0), 0)
        columns = Columns(116, 1)
        mine, other = item.get(key, {}), item.get("old" if key == "new" else "new", {})
        self._values[key] = {}
        if self._reading:
            mine = {name: m.INBOX_FACT_LOADING() for name in FACTS if name != "Folder"}
        names = [*dict.fromkeys((*mine, *other))]
        if path and "Folder" not in names:
            names.append("Folder")
            mine = {**mine, "Folder": str(Path(path).parent)}
        for name in sorted(names, key=lambda n: list(FACTS).index(n) if n in FACTS else 99):
            value = str(mine.get(name) or m.INBOX_NOTHING())
            style = "mono" if name == "Folder" else "ok" if name in better else "body"
            label = FACTS[name]() if name in FACTS else name
            shown = self._values[key][name] = Words(value, style)
            row = table_row(facts, columns, Words(label, "soft"), shown, margins=(0, 4, 0, 4))
            row.setMinimumHeight(30)
        card.column.addWidget(facts)
        card.column.addStretch(1)
        return card

    def _answers(self, c: InboxChoices, always: Callable[[], object] | None) -> Parts:
        old = str(self._item.get("old", {}).get("Format") or "").split(",")[0].split(" ")[0]
        takes = m.INBOX_TAKES(format=old) if old else m.INBOX_TAKES_ANY()
        beside = m.INBOX_BESIDE(format=old) if old else m.INBOX_BESIDE_ANY()
        off = words.ANSWER_ONE_MATCH() if self._several else ""
        self.picks = RadioCards(
            m.INBOX_KEEP(),
            (
                Choice("new", m.INBOX_NEW(), "" if self._several else takes, off=off),
                Choice(
                    "old",
                    m.INBOX_KEEP_OLD(),
                    "" if self._several else m.INBOX_TO_RECOVERY(),
                    off=off,
                ),
                Choice("both", m.INBOX_BOTH(), beside),
            ),
        )
        self.group = self.picks.group
        for key, reason in self._item.get("album_limits", {}).items():
            self._choice_note(key, reason)
        left = column(Words(m.INBOX_KEEP(), "section"), self.picks, spacing=8)
        left.addStretch(1)
        then = Card("", (16, 14, 16, 12), 10)
        then.column.addWidget(Words(m.INBOX_WHAT(), "section"))
        self.tags = Pick()
        self.tags.setAccessibleName(m.INBOX_COPY_TAGS())
        for value, text in tag_words().items():
            self.tags.addItem(text, value)
        self.tags.setCurrentIndex(self.tags.findData(c.copy_tags))
        self.tags.setMinimumWidth(scaled(self.tags, 264))
        if self._several:
            self.tags.setParent(then)
            self.tags.hide()
        else:
            then.column.addLayout(line(Words(m.INBOX_TAGS(), "strong"), self.tags, spacing=10))
        self.detail = column(spacing=8)
        then.column.addLayout(self.detail)
        then.column.addStretch(1)
        if always is not None:
            then.column.addWidget(rule())
            more = Button(m.INBOX_ALWAYS_BETTER(), always, kind="quiet")
            count = self._item.get("copies_waiting")
            note = words.ANSWER_COUNT(count=str(count)) if count else m.INBOX_TIRED()
            then.column.addLayout(line(Words(note, "hint"), 1, more))
        return Parts(Columns(1, 1), left, then, top=True, least=640)

    def _say(self, text: str, *, done: bool = False, hints: Sequence[str] = ()) -> None:
        clear(self.detail)
        for index, sentence in enumerate(text.splitlines()):
            line = Tick(sentence) if done else Words(sentence, "soft")
            if index < len(hints):
                line.setToolTip(hints[index])
                line.setAccessibleDescription(hints[index])
            self.detail.addWidget(line)

    def _choice_note(self, key: str, reason: str = "") -> None:
        card = self.picks.cards[key]
        note = reason or card.choice.note
        card.note.say(note)
        card.button.setAccessibleDescription(note)

    def _update(self) -> None:
        key = self.picks.value()
        if not key:
            return
        choice = self.picks.cards[key].choice
        details = self._item.get("effects", {}).get(key, {}).get(self.tags.currentData())
        ready = bool(details and self._decide)
        self.confirm.setText(choice.title.replace("&", "&&") if ready else m.INBOX_GO_ON())
        self.confirm.setEnabled(ready)
        for side, card in self.sides.items():
            card.set_kind("chosen" if key in {side, "both"} else "strong")
        if self._api:
            self._confirmation = ""
            self.tags.setEnabled(key == "new")
            self._say(m.INBOX_READING())
            self.promise.say(choice.note)
            api = self._api
            params = {"song": str(self._item["path"]), "keep": key, "tags": self.tags.currentData()}
            locale = copy_context()

            def compare() -> None:
                self._preview.start(
                    key, lambda _: locale.run(api().invoke, "library.intake.answer.preview", params)
                )

            self._preview.replace_when_idle(compare)
            return
        if not ready:
            self._say(m.INBOX_NO_PREVIEW())
            self.promise.say(m.INBOX_NO_PREVIEW())
            return
        self._say(str(details), done=True)
        changes = 2 if key == "new" else 1
        first = m.INBOX_BOTH_SAVED() if changes == 2 else m.INBOX_ONE_SAVED()
        self.promise.say(m.INBOX_CHANGES_FILES(n=changes), first)

    def _shown(self, key: str, answer: Row) -> None:
        if key != self.picks.value() or self._send.busy:
            return
        ready = answer.get("status") == "ready"
        allowed = self._ctx.may_write()
        self._confirmation = str(answer.get("confirmation_id") or "") if ready and allowed else ""
        effects = str(answer.get("effects") or m.INBOX_NO_PREVIEW())
        if self._confirmation:
            self._choice_note(key)
            self._say(effects, done=True, hints=answer.get("path_hints", ()))
            self.confirm.setText(self.picks.cards[key].choice.title.replace("&", "&&"))
            self.confirm.setEnabled(True)
            self.promise.say(
                m.INBOX_CHANGES_FILES(n=2 if key == "new" else 1),
                m.INBOX_BOTH_SAVED() if key == "new" else m.INBOX_ONE_SAVED(),
            )
        else:
            self.confirm.setEnabled(False)
            reason = m.INBOX_UNAVAILABLE() if ready else effects
            if answer.get("blocked_choice") == key:
                self._choice_note(key, reason)
                clear(self.detail)
                self.promise.say(m.INBOX_NO_PREVIEW())
                return
            self._say(reason)
            self.promise.say(words.ANSWER_CONTINUE() if answer.get("resume") else reason)

    def _failed(self, _phase: str, _why: str) -> None:
        self._sent("", {})

    def _sent(self, _phase: str, answer: Row) -> None:
        if answer.get("status") in {"filed", "removed_as_copy"}:
            self.accept()
            return
        self.setEnabled(True)
        self._confirmation = ""
        self.confirm.setEnabled(False)
        reason = str(answer.get("message") or m.INBOX_CHOICE_REFUSED())
        self._say(reason)
        self.promise.say(reason)

    def _confirm(self) -> None:
        key = self.picks.value()
        if self._api:
            if not self._confirmation or self._send.busy or not self._ctx.may_write():
                return
            api = self._api
            token, self._confirmation = self._confirmation, ""
            self.confirm.setEnabled(False)
            self.setEnabled(False)
            self.promise.say(m.INBOX_READING())
            from beatneat.automation.inbox_operations import desktop_answer

            locale = copy_context()
            self._send.start("answer", lambda _: locale.run(desktop_answer, api(), token))
            return
        if not (self._decide and key and self.confirm.isEnabled()):
            return
        self.confirm.setEnabled(False)
        answer = self._decide(key, self.tags.currentData())
        if answer is True:
            self.accept()
            return
        # A refused preview cannot be used a second time.
        self._decide = None
        self._sent(key, {"message": answer})


def _media(
    service: Callable[[], Any], paths: tuple[str, ...], question: str | None = None
) -> Media:
    """Read the pair on the existing media worker. A waveform is optional."""
    sizes: dict[str, tuple[int, int]] = {}
    comparison: Row = {}
    if question is not None:
        from beatneat.automation.inbox_comparison import read_comparison

        comparison = read_comparison(
            service(), Path(paths[0]), Path(paths[1]), question, details=True
        )
        covers = read_covers(paths, sizes=sizes)
    else:
        covers = read_covers(paths)

    peaks: dict[str, Any] = {}
    for path in paths:
        try:
            answer = service().invoke("library.duplicates.waveforms", {"paths": [path]})
            for row in answer.get("copies", ()):
                peaks[path] = row["peaks"]
        except (ValueError, RuntimeError, OSError, KeyError):
            continue
    return covers, peaks, comparison, sizes


class Album(SubPage):
    """An album of which some songs are filed and one is not sure."""

    def __init__(
        self,
        item: Row,
        parent: QWidget | None = None,
        ctx: MenuContext | None = None,
        decide: Callable[[str], bool] | None = None,
        open_proposal: Callable[[], object] | None = None,
        *,
        show_filed: Callable[[], object] | None = None,
    ) -> None:
        tracks = list(item.get("tracks", ()))
        title = str(item.get("album") or item["title"])
        about = [item.get("artist"), item.get("year"), m.INBOX_SONGS(n=len(tracks))]
        if item.get("arrived"):
            about.append(m.INBOX_ARRIVED_AT(time=str(item["arrived"])))
        super().__init__(title, " · ".join(str(part) for part in about if part), m.INBOX_HEADING())
        if parent is not None:
            self.setParent(parent)
        self._open_proposal = open_proposal
        self._item, self._ctx, self._decide = item, ctx, decide
        filed = [song for song in tracks if song.get("state") == "filed"]
        waits = [n for n, song in enumerate(tracks, 1) if song.get("state") != "filed"]
        if filed and show_filed is not None:
            self.heading.add(Button(m.INBOX_SHOW_FILED(n=len(filed)), show_filed))
        if filed and waits:
            self.main.addWidget(self._banner(len(filed), waits, len(tracks)))
        self.tracks = self._songs(title, tracks)
        frame = Card("", (1, 1, 1, 1), 0)
        frame.column.addWidget(self.tracks)
        left = column(frame, spacing=8)
        if item.get("companions"):
            left.addWidget(Words(m.INBOX_COMPANIONS(), "hint"))
        left.addStretch(1)
        right = column(self._question(waits), spacing=0)
        right.addStretch(1)
        self._shares = Columns(1, 372)
        self.main.addLayout(Parts(self._shares, left, right, top=True, least=760))
        self.main.addStretch(1)

    def resizeEvent(self, event: QResizeEvent) -> None:
        # The wide drawing has a little more room for the answers.
        self._shares.shares = (1, 400 if event.size().width() >= scaled(self, 1100) else 372)
        self.main.invalidate()
        super().resizeEvent(event)

    def _banner(self, filed: int, waits: list[int], total: int) -> Card:
        card = Card("soft", (14, 10, 14, 10), 0)
        words = joined(m.INBOX_IN_LIBRARY(n=filed), m.INBOX_WAITING_FOR_YOU(n=len(waits)))
        beside = m.INBOX_GOES_BESIDE(n=str(waits[0])) if len(waits) == 1 else m.INBOX_DID_NOT_WAIT()
        text = column(Words(words, "strong"), Words(beside, "soft"), spacing=2)
        done = m.INBOX_PART_OF(n=str(filed), total=str(total))
        meter = line(Meter(filed, total, done), Words(done, "strong"), spacing=12)
        cover = Cover(self._item.get("cover"), 44)
        card.column.addLayout(Parts(Columns(44, 1, 0), cover, Plain(text), Plain(meter)))
        return card

    def _songs(self, title: str, tracks: list[Row]) -> SongTable:
        table = SongTable(
            title,
            (m.INBOX_NUMBER(), m.INBOX_SONG(), m.INBOX_DURATION(), m.INBOX_STATE()),
            (44, 454, 72, 220),
            rows=14,
        )
        for number, song in enumerate(tracks, 1):
            row = table.add(
                (
                    (str(number), "", ""),
                    (str(song["title"]), "", ""),
                    (str(song.get("length", "")), "", ""),
                    ("", "", ""),
                )
            )
            if song.get("state") == "filed":
                badge = Badge(
                    m.INBOX_FILED_AT(time=str(song.get("time", ""))).strip(), "ok", "check"
                )
            else:
                badge = Badge(str(song.get("state_text") or m.INBOX_WHICH_ONE()), "accent", "ask")
                if table.marked < 0 and any(s.get("state") == "filed" for s in tracks):
                    table.marked = row
            table.keep(row, 3, Qt.ItemDataRole.AccessibleTextRole, badge.text())
            table.set_widget(row, 3, badge)
        return table

    def _question(self, waits: list[int]) -> Card:
        item = self._item
        card = Card("", (16, 14, 16, 14), 12)
        card.column.addWidget(Words(m.INBOX_WHICH(), "section"))
        name = str(item.get("file") or Path(str(item["path"])).name)
        about = [item.get("length"), m.INBOX_LOSSLESS() if item.get("lossless") else ""]
        file = column(
            Words(mono(name)), Words(" · ".join(str(a) for a in about if a), "hint"), spacing=2
        )
        play = _listen(self._ctx, item["path"], name)
        card.column.addLayout(line(*((play,) if play else ()), Plain(file), spacing=10))
        self.picks = RadioCards(
            m.INBOX_WHICH(),
            (self._candidate(i, c) for i, c in enumerate(item.get("candidates", ()))),
        )
        if not self.picks.cards:
            self.picks.hide()
        card.column.addWidget(self.picks)
        why = str(item.get("why") or item.get("reason") or "")
        if why:
            card.column.addWidget(Words(joined(bold(m.INBOX_WHY_ASKS()), why), "soft"))
        self.place = Pick()
        self.place.setAccessibleName(m.INBOX_FILE_WITH())
        for text in item.get("places", ()):
            self.place.addItem(str(text))
        if self.place.count():
            card.column.addLayout(
                column(Words(m.INBOX_FILE_WITH(), "label"), self.place, spacing=4)
            )
        card.column.addWidget(rule())
        self.use = Button(m.INBOX_USE(), self._use, kind="primary")
        self.search = Button(m.INBOX_SEARCH())
        leave = Button(m.INBOX_LEAVE(), self.reject, kind="quiet")
        for button in (self.use, self.search):
            button.setEnabled(False)
            button.setToolTip(m.INBOX_UNAVAILABLE())
        if self._decide is None and self._open_proposal:
            self.use.setText(words.ANSWER_OPEN())
            self.use.setEnabled(True)
            self.use.setToolTip("")
            self.use.clicked.connect(self._open_proposal)
        if self._ctx is not None and self._ctx.search is not None:
            self.search.setEnabled(True)
            self.search.setToolTip("")
            self.search.clicked.connect(partial(self._search, str(item["path"])))
        card.column.addLayout(line(self.use, self.search, leave))
        self.then = Words(m.INBOX_THEN_BY_ITSELF(), "hint")
        if self._decide is None:
            self.then.hide()
        card.column.addWidget(self.then)
        self.picks.changed.connect(lambda _key: self._chosen())
        return card

    def _search(self, path: str, _checked: bool = False) -> None:
        if self._ctx is not None and self._ctx.search is not None:
            self._ctx.search(path)

    @staticmethod
    def _candidate(index: int, song: Row) -> Choice:
        apart, note, same = song.get("seconds"), "", False
        if isinstance(apart, int):
            same = apart == 0
            words = m.INBOX_SHORTER if apart < 0 else m.INBOX_LONGER
            note = m.INBOX_SAME_LENGTH() if same else words(n=abs(apart))
        return Choice(
            str(index),
            str(song["title"]),
            str(song.get("note", "")),
            right=str(song.get("length", "")),
            right_note=note,
            right_ok=same,
        )

    def _chosen(self) -> None:
        self.use.setEnabled(
            bool(self._open_proposal) or (self._decide is not None and bool(self.picks.value()))
        )
        if self.use.isEnabled():
            self.use.setToolTip("")

    def _use(self) -> None:
        if self._decide is not None and self.picks.value() and self._decide(self.picks.value()):
            self.accept()


__all__ = ["Album", "Compare"]
