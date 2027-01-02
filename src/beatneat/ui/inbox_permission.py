"""The confirmation id never leaves the dialog that displayed its preview."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Final, Protocol

from PySide6.QtWidgets import QWidget

from beatneat.application.standing_permission import PermissionLine, PermissionPreview
from beatneat.domain.inbox import ChoiceChange, InboxChoices, InboxFolder
from beatneat.messages import Catalog, Message
from beatneat.ui import messages_inbox as m
from beatneat.ui.inbox_choices import program_names
from beatneat.ui.inbox_look import (
    Amber,
    Button,
    Card,
    Columns,
    Note,
    Parts,
    Plain,
    Sheet,
    Tick,
    Words,
    column,
    fill,
    joined,
    mono,
    struck,
)

# The service says each line in English and names it, so that a translation can stand for it.
LINES: Final[dict[str, Message]] = {
    "tags_and_cover": m.INBOX_MAY_TAGS_COVER,
    "tags": m.INBOX_MAY_TAGS,
    "tempo_key": m.INBOX_MAY_TEMPO,
    "mood": m.INBOX_MAY_MOOD,
    "loudness": m.INBOX_MAY_LOUDNESS,
    "repair": m.INBOX_MAY_REPAIR,
    "move": m.INBOX_MAY_MOVE,
    "rename_and_move": m.INBOX_MAY_RENAME,
    "remove_empty": m.INBOX_MAY_EMPTY,
    "copies_both": m.INBOX_MAY_BOTH,
    "copies_better": m.INBOX_MAY_BETTER,
    "copies_new": m.INBOX_MAY_NEW,
    "copy_tags_old": m.INBOX_MAY_OLD_TAGS,
    "copy_tags_new": m.INBOX_MAY_NEW_TAGS,
    "copy_tags_new_fill_gaps": m.INBOX_MAY_GAPS,
    "playlist": m.INBOX_MAY_LIST,
    "not_sure": m.INBOX_ASKS_SURE,
    "not_sure_album": m.INBOX_ASKS_ALBUM,
    "have_it": m.INBOX_ASKS_HAVE,
    "copy_would_lose": m.INBOX_ASKS_LOSE,
    "recycle_bin": m.INBOX_ASKS_BIN,
    "errors": m.INBOX_ASKS_ERRORS,
    "many_songs": m.INBOX_ASKS_MANY,
    "delete": m.INBOX_NEVER_DELETE,
    "lossless": m.INBOX_NEVER_LOSSLESS,
    "sound": m.INBOX_NEVER_SOUND,
    "other_songs": m.INBOX_NEVER_OTHER,
    "your_songs": m.INBOX_NEVER_YOURS,
}
_ENGLISH: Final = Catalog("en")


def sentence(line: PermissionLine) -> str:
    """The line in the language of the window. Only where the English sentence is exactly the
    one that the service will hold the person to; any other line stays as the service says it."""

    message = LINES.get(line.key)
    if message is None:
        return line.text
    values = {key: value for key, value in line.values.items() if key in message.fields}
    if isinstance(programs := values.get("programs"), tuple | list):
        values["programs"] = program_names([str(program) for program in programs])
        english = " and ".join
        names = [program_names([str(program)]) for program in programs]
        listed = names[0] if len(names) == 1 else english((", ".join(names[:-1]), names[-1]))
    else:
        listed = ""
    if values.keys() != message.fields.keys():
        return line.text
    source = _ENGLISH.render(message, **(values | ({"programs": listed} if listed else {})))
    return message(**values) if source == line.text else line.text


class Rules(Protocol):
    def folders(self) -> tuple[InboxFolder, ...]: ...
    def choices(self, folder: Path) -> InboxChoices: ...
    def change(
        self,
        folder: Path,
        values: Mapping[str, Any],
        *,
        in_window: bool,
        save_before_asking: bool = False,
    ) -> ChoiceChange: ...
    def preview_permission(self, folder: Path) -> PermissionPreview: ...
    def give_permission(self, folder: Path, confirmation_id: str) -> InboxFolder: ...
    def withdraw_permission(self, folder: Path) -> InboxFolder: ...


class PermissionDialog(Sheet):
    """Everything the preview names: what the folder may do, what never happens, when it asks.
    Later: only what allows more than the person allowed."""

    def __init__(
        self,
        rules: Rules,
        folder: Path,
        preview: PermissionPreview,
        parent: QWidget | None = None,
        *,
        settings: bool = False,
        writable: Callable[[], bool] = lambda: True,
    ) -> None:
        extra = bool(preview.new)
        super().__init__(
            parent,
            (m.INBOX_SETTING() if settings else m.INBOX_WIDER()) if extra else m.INBOX_ASK_FIRST(),
            self._about(folder, preview, extra, settings),
        )
        self.WIDTH = 655 if extra else 760
        self._writable = writable
        self._rules = rules
        self._path = folder
        self._preview = preview
        blocked = bool(preview.problem or not preview.confirmation_id or not (extra or preview.may))
        self.problem = Note(kind="danger", mark="warning", tone="danger")
        self.main.addWidget(self.problem)
        self.problem.say((preview.problem or m.INBOX_BLOCKED()) if blocked else "")
        if extra:
            self.head.setContentsMargins(18, 10, 18, 4)
            self.main.setContentsMargins(18, 4, 18, 10)
            self.main.setSpacing(8)
            self._changes(preview, settings)
        else:
            self._everything(preview)
        cancel = Button(
            (m.INBOX_STILL_PREPARE() if settings else m.INBOX_KEEP_ASKING())
            if extra
            else m.INBOX_NOT_NOW(),
            self.reject,
        )
        cancel.setDefault(True)
        self.confirm = Button(
            m.INBOX_MORE() if extra else m.INBOX_CONFIRM(), self._give, kind="write"
        )
        self.confirm.setEnabled(not blocked and writable())
        self.foot.add(cancel, self.confirm)
        cancel.setFocus()

    @staticmethod
    def _about(folder: Path, preview: PermissionPreview, extra: bool, settings: bool) -> str:
        if extra:
            words = m.INBOX_SETTING_FOR if settings else m.INBOX_WIDER_FOR
            return fill(words, folder=mono(folder))
        place = next(
            (line.values["destination"] for line in preview.may if "destination" in line.values),
            "",
        )
        if place:
            return fill(m.INBOX_ONLY_TO, folder=mono(folder), place=mono(place))
        return joined(m.INBOX_ONLY() + ":", mono(folder))

    def _everything(self, preview: PermissionPreview) -> None:
        def group(title: str, lines: Iterable[PermissionLine], mark: str, tone: str) -> Plain:
            ticks = (Tick(sentence(line), mark, tone) for line in lines)
            box = column(Words(title, "group"), *ticks, spacing=8)
            box.addStretch(1)
            return Plain(box)

        sides = [group(m.INBOX_MAY(), preview.may, "check", "ok")] if preview.may else []
        if preview.never:
            sides.append(group(m.INBOX_NEVER(), preview.never, "cross", "danger"))
        if sides:
            shares = Columns(*(1 for _side in sides))
            self.main.addLayout(Parts(shares, *sides, spacing=24, top=True, least=560))
        if preview.asks:
            box = Card("box", (14, 10, 14, 10), 6)
            asks = [sentence(line) for line in preview.asks]
            if any(", " in text for text in asks):
                box.column.addWidget(Words(m.INBOX_STOPS(), "strong"))
                for text in asks:
                    box.column.addWidget(Tick(text, "ask", "accent"))
            else:  # short enough to read as one sentence
                last = asks.pop()
                words = m.INBOX_AND(first=", ".join(asks), last=last) if asks else last
                box.column.setSpacing(2)
                box.column.addWidget(Words(m.INBOX_STOPS(), "strong"))
                box.column.addWidget(Words(words + ".", "soft"))
            self.main.addWidget(box)
        self.main.addWidget(Amber(m.INBOX_BACKUP_FIRST(), m.INBOX_ONE_ENTRY()))
        self.main.addWidget(Words(m.INBOX_TAKE_BACK(), "soft"))

    def _changes(self, preview: PermissionPreview, settings: bool) -> None:
        from beatneat.ui.inbox_followed import allows_words, change_words

        for change in preview.new:
            name, allowed, now = change_words(change)
            box = Card("", (14, 10, 14, 10), 4)
            box.column.addWidget(Words(name, "label"))
            words = Words(struck(allowed, now), "large")
            words.setAccessibleName(m.INBOX_FROM_TO(old=allowed, new=now))
            box.column.addWidget(words)
            self.main.addWidget(box)
        news = dict.fromkeys(allows_words(change) for change in preview.new)
        self.main.addWidget(Amber(m.INBOX_NEW_HERE(), " ".join(news)))
        if any(change.name == "copies" for change in preview.new):
            if any(line.key == "copy_would_lose" for line in preview.asks):
                self.main.addWidget(Tick(m.INBOX_STILL_ALBUM(), "message", "accent"))
            if any(line.key == "lossless" for line in preview.never):
                self.main.addWidget(Tick(m.INBOX_STILL_NEVER(), "cross", "danger"))
        self.main.addWidget(Words(m.INBOX_UNTIL_SAVE() if settings else m.INBOX_UNTIL(), "soft"))

    def _refuse(self, text: str) -> None:
        self.problem.say(text)
        self.fit()

    def _give(self) -> None:
        if not self.confirm.isEnabled():
            return
        self.confirm.setEnabled(False)
        if not self._writable():
            self._refuse(m.INBOX_BLOCKED())
            return
        try:
            self._rules.give_permission(self._path, self._preview.confirmation_id)
        except (ValueError, RuntimeError, OSError) as exc:
            self._refuse(str(exc))
            return
        self.accept()


def change_folder(
    parent: QWidget | None,
    rules: Rules,
    path: Path,
    values: Mapping[str, Any],
    *,
    writable: Callable[[], bool] = lambda: True,
) -> bool:
    """The service stages wider changes. Never retry one as an unconfirmed save."""
    if not writable():
        return False
    change = rules.change(path, values, in_window=True)
    if change.asks:
        preview = rules.preview_permission(path)
        if preview.new != change.asks:
            return False
        return bool(PermissionDialog(rules, path, preview, parent, writable=writable).exec())
    return change.saved.issuperset(values)


__all__ = ["LINES", "PermissionDialog", "Rules", "change_folder", "sentence"]
