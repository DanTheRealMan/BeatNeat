"""The six quick choices, shared by Setup, Settings and Review."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, get_args

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMenu, QWidget

from beatneat.config import UserSettings
from beatneat.domain.inbox import InboxChoices, PlaylistProgram
from beatneat.messages import display_number
from beatneat.ui import messages_inbox as m
from beatneat.ui.inbox_look import Marked, MenuField, add_choice, fill, joined, mono

PROGRAMS: dict[str, str] = dict(
    zip(
        get_args(PlaylistProgram.__value__),
        ("Plex", "Kodi", "Jellyfin", "Emby", "Navidrome", "JRiver", ""),
        strict=True,
    )
)
QUICK = ("check_schedule", "copies", "copy_tags", "loudness", "destination", "playlist")
LINKS = {
    "check_schedule": ("intake_check_time", m.INBOX_WAITING),
    "copies": ("duplicate_copies_quality_order", m.INBOX_BETTER_LINK),
    "copy_tags": ("field_policy_title", m.INBOX_FIELDS_LINK),
    "loudness": ("audio_leveling_target_lufs", m.INBOX_TARGET),
    "destination": ("default_library_location", m.INBOX_ADD_ROOT),
    "playlist": ("plex_enabled", m.INBOX_SERVERS),
}


@dataclass(frozen=True)
class MenuContext:
    settings: UserSettings
    roots: tuple[Path, ...] = ()
    playlists: tuple[str, ...] = ()
    connected: tuple[str, ...] = ()
    mood_available: bool = False
    # The room on the backup drive, in words and in bytes ("" and 0: not measured).
    room: str = ""
    room_bytes: int = 0
    help: Callable[[], None] | None = None
    # What a page can do with one file: play it, look for its song online.
    play: Callable[[Sequence[Path]], object] | None = None
    search: Callable[[str], object] | None = None
    open_setting: Callable[[str], None] = field(default=lambda key: None)
    writable: bool = True
    access: Callable[[], bool] = field(default=lambda: True)

    def may_write(self) -> bool:
        return self.writable and self.access()


def program_name(key: str) -> str:
    return PROGRAMS[key] or m.INBOX_FILE()


def playlist_place(parent: QWidget, current: Path | None) -> Path | None:
    folder = QFileDialog.getExistingDirectory(parent, m.INBOX_PLAYLIST_FOLDER(), str(current or ""))
    return Path(folder) if folder else None


def program_names(programs: Sequence[str]) -> str:
    """The programs in a sentence: "Plex and Kodi"."""

    names = [program_name(program) for program in programs]
    if len(names) < 2:
        return "".join(names)
    return m.INBOX_AND(first=", ".join(names[:-1]), last=names[-1])


def options(c: InboxChoices, ctx: MenuContext, *, short: bool = False) -> dict[str, dict[Any, str]]:
    """The words of every choice. ``short``: for the narrow fields of the steps."""

    def minutes(n: int) -> str:
        return m.INBOX_MINUTES(n=str(n))

    def hours(n: int) -> str:
        return m.INBOX_HOURS(n=str(n))

    def quarter(n: int) -> str:
        return m.INBOX_EACH(time=f"{n} min" if short else minutes(n))

    return {
        "check_schedule": {
            "every_15_minutes": quarter(15),
            "every_30_minutes": quarter(30),
            "hourly": m.INBOX_HOUR(),
            **{f"every_{n}_hours": m.INBOX_EACH(time=hours(n)) for n in (2, 6, 12)},
            "daily": m.INBOX_DAILY(time=c.check_time),
            "at_start": m.INBOX_START(),
            "off": m.INBOX_HAND(),
        },
        "copies": {
            "ask": m.INBOX_ASK(),
            "better": m.INBOX_BETTER(),
            "new": m.INBOX_NEW(),
            "both": m.INBOX_BOTH(),
        },
        "copy_tags": {
            "old": m.INBOX_OLD_TAGS(),
            "new": m.INBOX_NEW_TAGS(),
            "new_fill_gaps": m.INBOX_GAPS(),
        },
        "loudness": {"off": m.INBOX_OFF(), "playback_tags": m.INBOX_PLAYBACK()},
        "destination": {**{p: str(p) for p in ctx.roots}, False: m.INBOX_STAY()},
        "playlist": {"": m.INBOX_NONE(), **{p: p for p in (*ctx.playlists, c.playlist) if p}},
        "mode": {
            "prepare_only": m.INBOX_PREPARE(),
            "clean_and_file": m.INBOX_CLEAN(),
            "my_choice": m.INBOX_CUSTOM(),
        },
        "settle_minutes": {n: m.INBOX_AFTER(time=minutes(n)) for n in (2, 5, 10, 30)},
        "album_wait_minutes": {
            0: m.INBOX_NO_WAIT(),
            30: minutes(30),
            60: minutes(60),
            120: hours(2),
            360: hours(6),
            1440: m.INBOX_DAY(),
        },
        "source_retry_days": {
            1: m.INBOX_TRY(time=m.INBOX_DAY()),
            **{n: m.INBOX_TRY(time=m.INBOX_DAYS(n=str(n))) for n in (3, 7)},
        },
        "unsure_album": {"sure_songs": m.INBOX_SURE_SONGS(), "whole_album": m.INBOX_WHOLE()},
        "playlist_wait_hours": {6: hours(6), 24: hours(24), 72: m.INBOX_DAYS(n="3")},
        "run_songs": {n: m.INBOX_SONGS(n=n) for n in (25, 50, 100, 250)},
        "daily_limit": {n: m.INBOX_OVER(n=display_number(n)) for n in (250, 500, 1000, 5000)},
    }


def tag_words() -> dict[Any, str]:
    """Which tags and cover the kept file has, where the question stands beside the answer."""

    return {
        "old": m.INBOX_OLD_ONES(),
        "new": m.INBOX_NEW_ONES(),
        "new_fill_gaps": m.INBOX_NEW_GAPS(),
    }


def caption(name: str, c: InboxChoices, ctx: MenuContext, *, short: bool = False) -> str:
    value = getattr(c, name)
    if name == "playlist_programs":
        text = ", ".join(map(program_name, value)) or m.INBOX_NO_PROGRAM()
        if "playlist_file" in value and c.playlist_folder:
            return f"{text} · {c.playlist_folder}"
        return text
    if name == "destination" and (not c.move or value is None):
        return m.INBOX_STAY()
    if name == "playlist":
        if not value:
            return m.INBOX_NONE()
        if short or not c.playlist_programs:
            return str(value)
        return f"{value}: {caption('playlist_programs', c, ctx)}"
    if isinstance(value, bool):
        return m.INBOX_ON() if value else m.INBOX_OFF()
    return options(c, ctx, short=short).get(name, {}).get(value, str(value))


def explained(key: str, value: Any, ctx: MenuContext) -> str:
    """What one choice means, where its name does not say it."""

    if key == "loudness" and value == "playback_tags":
        return m.INBOX_PLAYBACK_NOTE(value=f"{ctx.settings.audio_leveling_target_lufs:g}")
    word = {
        ("copy_tags", "old"): m.INBOX_OLD_TAGS_NOTE,
        ("copy_tags", "new"): m.INBOX_NEW_TAGS_NOTE,
        ("copy_tags", "new_fill_gaps"): m.INBOX_GAPS_NOTE,
        ("destination", False): m.INBOX_STAY_NOTE,
        ("mode", "prepare_only"): m.INBOX_PROPOSE,
        ("mode", "clean_and_file"): m.INBOX_CLEAN_HINT,
        ("mode", "my_choice"): m.INBOX_CUSTOM_HINT,
    }.get((key, value))
    return word() if word is not None else ""


def plain_words(folder: str, c: InboxChoices, ctx: MenuContext) -> Marked:
    """What the choices come to, in whole sentences."""

    place = mono(folder) if folder else m.INBOX_CHOSEN()
    minutes = {"every_15_minutes": "15", "every_30_minutes": "30"}
    hours = {"every_2_hours": "2", "every_6_hours": "6", "every_12_hours": "12"}
    when = c.check_schedule
    if when in minutes:
        look = fill(m.INBOX_LOOK_MINUTES, n=minutes[when], folder=place)
    elif when in hours:
        look = fill(m.INBOX_LOOK_HOURS, n=hours[when], folder=place)
    elif when == "daily":
        look = fill(m.INBOX_LOOK_DAILY, time=c.check_time, folder=place)
    else:
        words = {"hourly": m.INBOX_LOOK_HOUR, "at_start": m.INBOX_LOOK_START}
        look = fill(words.get(when, m.INBOX_LOOK_HAND), folder=place)
    does: list[str] = [m.INBOX_DOES_FIND()]
    if c.repair:
        does.append(m.INBOX_DOES_REPAIR())
    adds = {
        (True, True, True): m.INBOX_DOES_ALL,
        (True, True, False): m.INBOX_DOES_TAGS_TEMPO,
        (True, False, True): m.INBOX_DOES_TAGS_MOOD,
        (True, False, False): m.INBOX_DOES_TAGS,
        (False, True, True): m.INBOX_DOES_TEMPO_MOOD,
        (False, True, False): m.INBOX_DOES_TEMPO,
        (False, False, True): m.INBOX_DOES_MOOD,
    }.get((c.tags, c.tempo_key, c.mood))
    if adds is not None:
        does.append(adds())
    if c.loudness != "off":
        does.append(m.INBOX_DOES_LOUDNESS())
    if c.move and c.destination is not None:
        does.append(fill(m.INBOX_DOES_MOVE, folder=mono(c.destination)))
    else:
        does.append(m.INBOX_DOES_STAY())
    steps = fill(m.INBOX_DOES, first=joined(*does[:-1], by=", "), last=does[-1])
    lines: list[str] = [look, steps]
    if c.playlist and c.playlist_programs:
        lines.append(
            fill(
                m.INBOX_THEN_LIST,
                name=c.playlist,
                programs=program_names(c.playlist_programs),
            )
        )
    if c.mode == "prepare_only":
        lines.append(m.INBOX_THEN_PREPARE())
    elif c.copies == "ask":
        lines.append(m.INBOX_THEN_ASK())
    else:
        lines.append(m.INBOX_THEN_UNSURE())
        lines.append(
            {
                "better": m.INBOX_THEN_BETTER,
                "new": m.INBOX_THEN_NEW,
                "both": m.INBOX_THEN_BOTH,
            }[c.copies]()
        )
    return joined(*lines)


class Choices:
    """The menus of one folder. ``short``: short words, and the programs in a menu of their own
    (the steps of a new folder). ``permitted``: the folder works by itself, so a choice that
    allows more asks for permission first, and its row says so."""

    def __init__(
        self,
        current: InboxChoices,
        ctx: MenuContext,
        edit: Callable[[dict[str, Any]], object],
        *,
        short: bool = False,
    ) -> None:
        self.current = current
        self.ctx = ctx
        self.edit = edit
        self.short = short
        self.permitted = False
        self.buttons: dict[str, MenuField] = {}
        for key in (*QUICK, "playlist_programs") if short else QUICK:
            button = MenuField()
            button.setObjectName("inbox_" + key)
            button.setMenu(QMenu(button))
            self.buttons[key] = button
        self.refresh(current)

    def refresh(self, c: InboxChoices, *, permitted: bool | None = None) -> None:
        self.current = c
        if permitted is not None:
            self.permitted = permitted
        values = options(c, self.ctx)
        for key, button in self.buttons.items():
            text = caption(key, c, self.ctx)
            button.show_choice(caption(key, c, self.ctx, short=self.short))
            button.setAccessibleName(getattr(m, "INBOX_" + key.upper())() + " · " + text)
            button.setToolTip(text)
            menu = button.menu()
            menu.clear()
            menu.setToolTipsVisible(True)
            if key == "playlist_programs":
                self._programs(menu)
            else:
                self._values(menu, key, values[key])
            menu.addSeparator()
            if key == "destination":
                link = add_choice(menu, m.INBOX_NAME_LINK(), link=True)
                link.triggered.connect(lambda: self.ctx.open_setting("naming_template"))
            field_name, message = LINKS["playlist" if key == "playlist_programs" else key]
            add_choice(menu, message(), link=True).triggered.connect(
                lambda checked=False, k=field_name: self.ctx.open_setting(k)
            )

    def _values(self, menu: QMenu, key: str, values: dict[Any, str]) -> None:
        c = self.current
        chosen: Any = getattr(c, key)
        if key == "destination":
            chosen = c.destination if c.move and c.destination else False
        elif key == "playlist":
            chosen = chosen or ""
        for value, title in values.items():
            on = value is False if chosen is False else value == chosen
            notes = [explained(key, value, self.ctx)]
            asks = key in {"copies", "loudness", "destination"} and value not in {
                "ask",
                "off",
                False,
            }
            if self.permitted and asks and not on:
                notes.append(m.INBOX_ASKS_FIRST())
            if key == "destination" and value is False and menu.actions():
                menu.addSeparator()
            action = add_choice(menu, title, "\n".join(note for note in notes if note))
            action.setData(value)
            action.setCheckable(True)
            action.setChecked(on)
            action.setEnabled(self.ctx.writable)
            if (
                key == "loudness"
                and value == "playback_tags"
                and not self.ctx.settings.loudness_tags_enabled
            ):
                action.setEnabled(False)
                action.setToolTip(m.INBOX_NO_TAGS())
            action.triggered.connect(lambda checked=False, k=key, v=value: self._choose(k, v))
        if key == "playlist":
            new = add_choice(menu, m.INBOX_NEW_LIST())
            new.setEnabled(self.ctx.writable)
            new.triggered.connect(self._new_list)
            if not self.short:
                menu.addSeparator()
                self._programs(menu)

    def _programs(self, menu: QMenu) -> None:
        for program in PROGRAMS:
            item = add_choice(menu, program_name(program), box=True)
            item.setCheckable(True)
            item.setChecked(program in self.current.playlist_programs)
            item.setEnabled(program in self.ctx.connected and self.ctx.writable)
            if program not in self.ctx.connected:
                item.setToolTip(m.INBOX_NOT_CONNECTED())
            item.triggered.connect(lambda checked, p=program: self._program(p, checked))
            if program == "playlist_file" and item.isChecked():
                place = self.current.playlist_folder
                change = add_choice(
                    menu,
                    m.INBOX_CHANGE() if place else m.INBOX_CHOOSE_FOLDER(),
                    str(place or ""),
                    link=True,
                )
                change.setEnabled(self.ctx.writable)
                change.triggered.connect(self._change_place)

    def _change_place(self) -> None:
        if place := playlist_place(self.buttons["playlist"], self.current.playlist_folder):
            self.edit({"playlist_folder": place})

    def _new_list(self) -> None:
        name, ok = QInputDialog.getText(
            self.buttons["playlist"], m.INBOX_NEW_LIST(), m.INBOX_LIST(), text=m.INBOX_MIX()
        )
        if ok and name.strip():
            self.edit({"playlist": name.strip()})

    def _program(self, program: str, checked: bool) -> None:
        selected: set[str] = set(self.current.playlist_programs)
        changes: dict[str, Any] = {}
        if checked and program == "playlist_file":
            place = playlist_place(self.buttons["playlist"], self.current.playlist_folder)
            if place is None:
                self.refresh(self.current)
                return
            changes["playlist_folder"] = place
        if checked:
            selected.add(program)
        else:
            selected.discard(program)
        self.edit({**changes, "playlist_programs": tuple(p for p in PROGRAMS if p in selected)})

    def _choose(self, key: str, value: Any) -> None:
        if key == "destination":
            self.edit({"move": False} if value is False else {"destination": value, "move": True})
        elif key == "playlist" and not value:
            self.edit({"playlist": "", "playlist_programs": ()})
        else:
            self.edit({key: value})
