"""A new Inbox folder: where the music arrives, what happens by itself, and the way of a song.

The page stands in the place of the Inbox (``SubPage``). Nothing is saved before its two buttons.
"""

import os
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QCheckBox, QFileDialog, QGridLayout, QLineEdit, QWidget

from beatneat.application.inbox_rules import missing_choice
from beatneat.application.recovery_capacity import recovery_disk_space
from beatneat.domain.inbox import InboxChoices
from beatneat.filesystem.file_identity import require_conversion_access
from beatneat.messages import Message, display_number
from beatneat.ui import messages_inbox as m
from beatneat.ui.inbox_choices import Choices, MenuContext, plain_words
from beatneat.ui.inbox_look import (
    Bar,
    Button,
    Card,
    Choice,
    Columns,
    Link,
    Node,
    Parts,
    Plain,
    RadioCards,
    SubPage,
    Tick,
    Words,
    bold,
    column,
    joined,
    led,
    level,
    line,
    rule,
    scaled,
)
from beatneat.ui.inbox_look import Path as StepPath
from beatneat.ui.inbox_permission import PermissionDialog, Rules
from beatneat.ui.messages_inbox_run import REASONS
from beatneat.ui.playlist_switches import ToggleSwitch
from beatneat.ui.service_task import TaskRunner

# The room one song and its backup take, for "That is about 1,500 songs".
_SONG = 32 * 1024**2


class Step(NamedTuple):
    mark: str
    title: Message
    hint: Message
    # The choices it shows: menus of ``Choices``, or a switch.
    keys: tuple[str, ...]
    # The setting that it follows, what that decides, and the name of its page.
    setting: str
    about: Message
    place: Message


STEPS = (
    Step(
        "arrive",
        m.INBOX_ARRIVE,
        m.INBOX_ARRIVE_HINT,
        ("check_schedule",),
        "intake_check_time",
        m.INBOX_AS_WAITING,
        m.INBOX_HEADING,
    ),
    Step(
        "identify",
        m.INBOX_IDENTIFY,
        m.INBOX_IDENTIFY_HINT,
        (),
        "full_auto_moderate_evidence",
        m.INBOX_AS_SURE,
        m.INBOX_AT_FULL_AUTO,
    ),
    Step(
        "copies",
        m.INBOX_DUPES,
        m.INBOX_COPIES_HINT,
        ("copies", "copy_tags"),
        "duplicate_copies_quality_order",
        m.INBOX_AS_QUALITY,
        m.INBOX_AT_COPIES,
    ),
    Step(
        "repair",
        m.INBOX_FIX,
        m.INBOX_FIX_HINT,
        ("repair",),
        "decode_verify_damaged_files",
        m.INBOX_AS_CHECKS,
        m.INBOX_AT_DAMAGED,
    ),
    Step(
        "measure",
        m.INBOX_MEASURE,
        m.INBOX_TEMPO_KEY,
        ("tempo_key",),
        "mood_model_directory",
        m.INBOX_AS_MOOD,
        m.INBOX_AT_ADDON,
    ),
    Step(
        "loudness",
        m.INBOX_LOUDNESS,
        m.INBOX_VOLUME_HINT,
        ("loudness",),
        "audio_leveling_target_lufs",
        m.INBOX_AS_TARGET,
        m.INBOX_LOUDNESS,
    ),
    Step(
        "tags",
        m.INBOX_TAGS,
        m.INBOX_WRITE_HINT,
        ("tags",),
        "embed_artwork",
        m.INBOX_AS_COVERS,
        m.INBOX_COVERS,
    ),
    Step(
        "folder",
        m.INBOX_NAME,
        m.INBOX_MOVES_TO,
        ("destination",),
        "naming_template",
        m.INBOX_AS_NAMES,
        m.INBOX_AT_NAMING,
    ),
    Step(
        "playlist",
        m.INBOX_LIST,
        m.INBOX_ADD_TO,
        ("playlist", "playlist_programs"),
        "plex_enabled",
        m.INBOX_AS_ACCOUNTS,
        m.INBOX_AT_PROGRAMS,
    ),
)


def folder_access(path: Path) -> bool:
    """Whether new files can be read and changed here. It asks Windows and writes nothing."""

    try:
        with os.scandir(path) as entries:
            next(entries, None)
        require_conversion_access(path)
    except OSError:
        return False
    return True


class StepCard(Plain):
    """One step: its circle, its name, what it does, its choices, and the setting behind it."""

    def __init__(self, step: Step, controls: list[QWidget], link: Link) -> None:
        self.box = column(spacing=0)
        self.box.setContentsMargins(4, 0, 4, 0)
        super().__init__(self.box)
        self.step, self.link, self.controls = step, link, controls
        self.node = Node(step.mark)
        middle = Qt.AlignmentFlag.AlignHCenter
        self.title = Words(step.title(), "strong")
        self.hint = Words(step.hint(), "hint")
        for words in (self.title, self.hint):
            words.setAlignment(middle | Qt.AlignmentFlag.AlignTop)
        inner = column(spacing=6)
        for control in controls:
            if isinstance(control, QCheckBox | Words):
                inner.addWidget(control, 0, middle)
            else:
                inner.addWidget(control)
        inner.addStretch(1)
        self.slots = Plain(inner)
        row = Parts(Columns(1), self.slots)
        self.box.addWidget(self.node, 0, middle)
        self.box.addSpacing(8)
        self.box.addWidget(self.title)
        self.box.addSpacing(5)
        self.box.addWidget(self.hint)
        self.box.addSpacing(7)
        self.box.addLayout(row)
        self.box.addSpacing(2)
        self.box.addWidget(link)
        self.box.addStretch(1)

    def show_state(self, on: bool) -> None:
        self.node.show_state("on" if on else "off")
        self.title.set_style("strong" if on else "quiet")


class InboxSetup(SubPage):
    """Choose a folder and what BeatNeat may do with what lands in it."""

    def __init__(
        self,
        ctx: MenuContext,
        parent: QWidget | None = None,
        *,
        save: Callable[[Path, InboxChoices], bool] | None = None,
        rules: Rules | None = None,
        current: InboxChoices | None = None,
        can_preview: bool = False,
    ) -> None:
        super().__init__(m.INBOX_TITLE(), m.INBOX_INTRO(), m.INBOX_HEADING())
        if parent is not None:
            self.setParent(parent)
        self.ctx = ctx
        self.save = save
        self.rules = rules
        self.can_preview = can_preview
        self.current = current or InboxChoices(destination=ctx.roots[0] if ctx.roots else None)
        self.menus = Choices(self.current, ctx, self._edit, short=True)
        self.switches: dict[str, QCheckBox] = {}
        self.cards: list[StepCard] = []
        self._columns = 0
        if ctx.help is not None:
            self.heading.add(Button(m.INBOX_HELP(), ctx.help, kind="quiet"))
        self._folder()
        self._modes()
        self._way()
        self._lower()
        self.main.addStretch(1)
        bar = Bar("write")
        self.add_bar(bar)
        self.reason = bar.words
        self._say = bar.say
        self._say(m.INBOX_CONDITIONAL(), m.INBOX_SEES())
        self.prepare = Button(m.INBOX_SAVE(), lambda: self._finish(False))
        self.allow = Button(m.INBOX_ALLOW(), lambda: self._finish(True), kind="write")
        bar.add(self.prepare, self.allow)
        self._reader = TaskRunner(self, asked=False)
        self._reader.succeeded.connect(self._show_access)
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(400)
        self._soon.timeout.connect(self._look)
        self._space = TaskRunner(self, asked=False)
        if ctx.settings.backup_directory and not ctx.room:
            root = Path(ctx.settings.backup_directory)
            self._space.succeeded.connect(self._room)
            self._space.start("space", lambda _progress: recovery_disk_space(root))
        self.path.textChanged.connect(self._typed)
        self._update()

    # -- the parts of the page ----------------------------------------------------------------

    def _folder(self) -> None:
        card = Card("", (16, 12, 16, 12))
        self.path = QLineEdit()
        self.path.setProperty("inboxField", "mono")
        self.path.setAccessibleName(m.INBOX_SOURCE())
        self.path.setFixedWidth(scaled(self.path, 300))
        self.access_line = Tick("", "check", "ok", style="soft")
        self.access_line.hide()
        row = line(
            Words(m.INBOX_SOURCE(), "strong"),
            self.path,
            Button(m.INBOX_CHOOSE(), self._choose),
            self.access_line,
            spacing=14,
        )
        card.column.addLayout(row)
        self.main.addWidget(card)

    def _modes(self) -> None:
        self.modes = RadioCards(
            m.INBOX_QUESTION(),
            (
                Choice("prepare_only", m.INBOX_PREPARE(), m.INBOX_PROPOSE()),
                Choice(
                    "clean_and_file", m.INBOX_CLEAN(), m.INBOX_CLEAN_HINT(), m.INBOX_RECOMMEND()
                ),
                Choice("my_choice", m.INBOX_CUSTOM(), m.INBOX_CUSTOM_HINT()),
            ),
            across=230,
        )
        self.modes.set_value(self.current.mode)
        self.modes.changed.connect(lambda mode: self._edit({"mode": mode}))
        self.main.addLayout(column(Words(m.INBOX_QUESTION(), "section"), self.modes, spacing=8))

    def _way(self) -> None:
        card = Card("", (16, 14, 16, 14), 12)
        card.column.addLayout(
            line(Words(m.INBOX_WAY(), "section"), 1, Words(m.INBOX_WAY_HINT(), "hint"))
        )
        self.steps = QGridLayout()
        self.steps.setContentsMargins(0, 2, 0, 0)
        self.steps.setHorizontalSpacing(0)
        self.steps.setVerticalSpacing(20)
        self.row = StepPath(self.steps)
        for step in STEPS:
            self.cards.append(self._step(step))
        self.row.nodes = [card.node for card in self.cards]
        self._arrange(5)
        card.column.addWidget(self.row)
        card.column.addWidget(rule())
        self.album = Words("", "soft")
        more = Button(
            m.INBOX_ALL_CHOICES(), lambda: self.ctx.open_setting("intake_folders"), kind="quiet"
        )
        card.column.addLayout(line(self.album, 1, more))
        card.column.addWidget(Words(m.INBOX_COVER_WAIT(), "soft"))
        self.main.addWidget(card)

    def _step(self, step: Step) -> StepCard:
        controls: list[QWidget] = []
        for key in step.keys:
            if key in self.menus.buttons:
                controls.append(self.menus.buttons[key])
                continue
            switch = ToggleSwitch("")
            switch.setAccessibleName(step.title())
            switch.setChecked(getattr(self.current, key))
            switch.toggled.connect(partial(self._switch, key))
            self.switches[key] = switch
            controls.append(switch)
        if not controls:
            controls.append(Words(m.INBOX_ALWAYS(), "label"))
        about, place = step.about(), step.place()
        if step.setting == "embed_artwork" and not self.ctx.settings.embed_artwork:
            about = m.INBOX_AS_NO_COVERS()
        if step.setting == "mood_model_directory" and self.ctx.mood_available:
            place = m.INBOX_AT_READY()
        link = Link(
            place,
            partial(self.ctx.open_setting, step.setting),
            before=about + " ",
            align=Qt.AlignmentFlag.AlignHCenter,
        )
        return StepCard(step, controls, link)

    def _lower(self) -> None:
        words = Card("", (16, 14, 16, 16), 8)
        words.column.addWidget(Words(m.INBOX_PLAIN(), "section"))
        self.summary = Words("", "large")
        words.column.addWidget(self.summary)
        words.column.addStretch(1)
        checks = Card("", (16, 14, 16, 14), 7)
        checks.column.addWidget(Words(m.INBOX_BEFORE(), "section"))
        room = self._room_words(self.ctx.room, self.ctx.room_bytes)
        known = bool(self.ctx.room)
        self.room_tick = Tick(room, "check" if known else "info", "ok" if known else "accent")
        self.room_line = self.room_tick.words
        checks.column.addWidget(self.room_tick)
        if self.ctx.settings.online_lookup_enabled:
            checks.column.addWidget(Tick(bold(m.INBOX_READY())))
        else:
            change = Link(
                m.INBOX_CHANGE(),
                partial(self.ctx.open_setting, "online_lookup_enabled"),
                style="body",
            )
            checks.column.addWidget(Tick(led(m.INBOX_OFFLINE()), "warning", "danger", link=change))
        if self.ctx.mood_available:
            checks.column.addWidget(Tick(bold(m.INBOX_MOOD_READY())))
        else:
            get = Link(
                m.INBOX_GET(),
                partial(self.ctx.open_setting, "mood_model_directory"),
                style="body",
            )
            get.setAccessibleName(f"{m.INBOX_MOOD()} · {m.INBOX_GET()}")
            checks.column.addWidget(Tick(led(m.INBOX_NO_MOOD()), "info", "accent", link=get))
        checks.column.addStretch(1)
        self.main.addLayout(Parts(Columns(1.5, 1), words, checks, top=True, least=640))

    # -- what is true of the folder and the drive -----------------------------------------------

    def _room_words(self, room: str, size: int) -> str:
        if not room:
            return joined(bold(m.INBOX_ROOM() + "."), m.INBOX_UNKNOWN())
        songs = size // _SONG
        about = ""
        if songs >= 10:
            digits = 10 ** (len(str(songs)) - 2)
            about = m.INBOX_ROOM_SONGS(count=display_number(songs // digits * digits))
        return joined(bold(m.INBOX_ROOM() + "."), m.INBOX_SPACE(amount=room), about)

    def _room(self, _phase: str, measured: tuple[int, int]) -> None:
        free = measured[1]
        if free <= 0:
            return
        room = f"{free / 1024**3:,.0f} GB" if free >= 10 * 1024**3 else f"{free / 1024**3:.1f} GB"
        self.ctx = replace(self.ctx, room=room, room_bytes=free)
        self.room_tick.show_state(self._room_words(room, free), "check", "ok")
        self._update()

    def _choose(self) -> None:
        path = QFileDialog.getExistingDirectory(self, m.INBOX_SOURCE())
        if path:
            self.path.setText(str(Path(path)))

    def _typed(self) -> None:
        self.access_line.hide()
        self._soon.start()
        self._update()

    def _look(self) -> None:
        path = Path(self.path.text().strip())
        if path.is_absolute():
            self._reader.replace_when_idle(lambda: self._ask(path))

    def _ask(self, path: Path) -> None:
        self._reader.start("access", lambda _progress: (path, folder_access(path)))

    def _show_access(self, _phase: str, answer: tuple[Path, bool]) -> None:
        path, fine = answer
        if str(path) != str(Path(self.path.text().strip())):
            return
        self.access_line.show_state(
            m.INBOX_ACCESS() if fine else m.INBOX_NO_ACCESS(),
            "check" if fine else "warning",
            "ok" if fine else "danger",
        )
        self.access_line.show()

    def done(self, result: int) -> None:
        self._soon.stop()
        super().done(result)

    # -- the steps in rows -----------------------------------------------------------------------

    def _arrange(self, columns: int) -> None:
        if columns == self._columns:
            return
        self._columns = columns
        for index, card in enumerate(self.cards):
            self.steps.addWidget(card, index // columns, index % columns)
        for index in range(9):
            self.steps.setColumnStretch(index, int(index < columns))
        self._level()

    def _level(self) -> None:
        """What stands side by side starts at one height, however long the words are."""

        width = max(60, self.row.width() // self._columns - 8)
        for start in range(0, len(self.cards), self._columns):
            row = self.cards[start : start + self._columns]
            level((card.title for card in row), width)
            level((card.hint for card in row), width)
            level((card.slots for card in row), width)

    def _fit_steps(self) -> None:
        room = self.width() - 2 * 24 - 2 * 17
        for columns in (9, 5, 3, 2):
            least = max(card.minimumSizeHint().width() for card in self.cards)
            if room >= columns * max(least, scaled(self, 118)):
                break
        self._arrange(columns)
        self._level()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_steps()
        # The row knows its width only after the page has been laid out.
        QTimer.singleShot(0, self, self._level)

    # -- choices ----------------------------------------------------------------------------

    def _switch(self, key: str, on: bool) -> None:
        # One step on or off is what "My choice" says; "Prepare only" stays as it is.
        mode = {"mode": "my_choice"} if self.current.mode == "clean_and_file" else {}
        self._edit({key: on, **mode})

    def _edit(self, values: dict[str, Any]) -> None:
        self.current = replace(self.current, **values)
        self.menus.refresh(self.current)
        self.modes.set_value(self.current.mode)
        self._update()

    def _update(self) -> None:
        c = self.current
        on = {
            "loudness": c.loudness != "off",
            "destination": c.move and c.destination is not None,
            "playlist": bool(c.playlist),
            "tempo_key": c.tempo_key or c.mood,
        }
        for card in self.cards:
            key = card.step.keys[0] if card.step.keys else ""
            card.show_state(on.get(key, bool(getattr(c, key, True))))
        self.row.update()
        sure = c.unsure_album == "sure_songs"
        self.album.say(
            joined(
                bold(m.INBOX_UNSURE_ALBUM() + ":"),
                m.INBOX_ALBUM_SURE() if sure else m.INBOX_ALBUM_WHOLE(),
            )
        )
        source = self.path.text().strip()
        self.prepare.setEnabled(bool(source) and self.ctx.writable and self.save is not None)
        self.summary.say(plain_words(source, c, self.ctx))
        missing = missing_choice(c)
        reason = m.INBOX_BLOCKED()
        if not self.prepare.isEnabled():
            reason = m.INBOX_NO_FOLDER()
        if not self.ctx.settings.online_lookup_enabled:
            reason = m.INBOX_OFFLINE()
        if (
            self.can_preview
            and self.prepare.isEnabled()
            and self.rules is not None
            and self.ctx.settings.online_lookup_enabled
            and self.ctx.room
            and self.current.mode != "prepare_only"
        ):
            reason = ""
        if missing:
            reason = REASONS[missing]()
            self._say(reason)
        else:
            self._say(m.INBOX_CONDITIONAL(), m.INBOX_SEES())
        self.allow.setEnabled(not reason)
        self.allow.setToolTip(reason)
        self.allow.setAccessibleDescription(reason)
        self._level()

    def _finish(self, allow: bool) -> None:
        path = Path(self.path.text().strip())
        if not self.ctx.may_write() or self.save is None or not self.save(path, self.current):
            self._say(m.INBOX_NO_SAVE())
            return
        if allow and self.rules is not None:
            # An edited path, refused choice or stale preview must not authorize a different folder.
            if self.rules.choices(path) != self.current:
                self._say(m.INBOX_NO_SAVE())
                return
            PermissionDialog(
                self.rules,
                path,
                self.rules.preview_permission(path),
                self,
                writable=self.ctx.may_write,
            ).exec()
        self.accept()


__all__ = ["InboxSetup", "folder_access"]
