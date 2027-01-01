"""The walk itself, inside the trial's window: open each tool, use it, and keep pictures of it.

``walk.py`` starts this file behind the trial's walls, over a throwaway demo library and without
a screen. It does what a person does (choose songs in Library, open a tool, check, read, apply,
read the question, undo), one step at a time while the window lives on. A tool that needs too long
is left, and a window that no longer answers ends itself, so that ``walk.py`` goes on with the
next tool. Pictures and ``steps.jsonl`` go to ``logs/walk`` inside the trial.
"""

from __future__ import annotations

import contextlib
import faulthandler
import json
import os
import re
import sys
import threading
import time
import traceback
from collections.abc import Callable, Generator, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.trial import isolation, window

FOLDER: Final = "walk"
STEPS: Final = "steps.jsonl"
NOW: Final = "now.txt"
HUNG: Final = 73
# The window's thread did nothing for this long: it hangs, and no step can end it.
_SILENCE: Final = 60.0
_TICK_MS: Final = 40
_QUIET_SECONDS: Final = 0.5
# A message in the corner leaves after eight seconds. This one does not.
_MESSAGE_SECONDS: Final = 15.0
# Places that are no tool, in the order of the walk. The check-up comes first of all in Tools.
PLACES: Final = {
    "home": "Home",
    "tools": "Tools",
    "checkup": "Library check-up",
    "activity": "Activity",
    "search": "Old names in the search",
    "order": "Every tool after every other",
}
# Where a narrow window has more to lose than its tools.
NARROW_PLACES: Final = ("home", "tools", "checkup", "activity")
# Names that a person still knows from an earlier version: the stop that has them now.
OLD_NAMES: Final = {
    "Other media servers": "media_servers.overview",
    "Kodi library": "media_servers.kodi_clean",
    "Kodi album covers": "media_servers.kodi_covers",
    "Kodi playlists": "media_servers.kodi_playlists",
    "JRiver playlists": "media_servers.jriver_places",
    "Plex playlists": "playlists.build",
    "Plex playlist repeats": "playlists.arrange",
}

# What a page says when it can't show what BeatNeat keeps.
_UNREADABLE: Final = re.compile(r"\b(?:could not|couldn't|can't) be (?:read|loaded)\b")

Wait = tuple[Callable[[], object], float]
Steps = Generator[Wait]


@dataclass(frozen=True, slots=True)
class Errand:
    """What a person does first so that a tool has something to do."""

    # Songs to select in Library: all whose path holds one of these words ("" is every song).
    songs: tuple[str, ...] = ()
    # Text fields to fill, by their name in the program. {music} is the library's folder.
    fill: tuple[tuple[str, str], ...] = ()
    # The card of "what to check" to choose; none: the widest one.
    scope: str = ""
    # Buttons to press for the check, by their words or their name in the program; none: the
    # page's own button.
    check: tuple[str, ...] = ()
    apply: str = ""
    # Tick only the first row, for a tool that takes one at a time.
    one: bool = False
    # Buttons to press before Apply, for a page where each result is a decision.
    choose: tuple[str, ...] = ()
    # An entry of More to use before Apply, by its name in the program.
    more: str = ""
    # A Plex playlist needs a rule before anything is listed: the songs of these ten years.
    decade: int = 0
    # The playlist to open on the Playlists page, by its name.
    playlist: str = ""
    # Lists to choose from: a part of the page, and the value.
    pick: tuple[tuple[str, str], ...] = ()
    # What another program does to a file before Undo is asked: "renames", "changes" or "removes"
    # the file at this path. Afterwards the file is as before, and Undo is asked again.
    meddle: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class Variant:
    """A tool once more, in another way of its own."""

    tool: str
    words: str
    errand: Errand


_SONG: Final = os.path.join(
    "{music}", "Copper Kettle Club", "Steam and Sugar", "01 Steam and Sugar.mp3"
)
# Not a button: the first of the covers that were found.
_FIRST_COVER: Final = "first cover"
_REPAIRS: Final = (os.path.join("Workshop", "Repairs"),)
_FORMATS: Final = os.path.join("{music}", "Workshop", "Formats")
_LOUD: Final = os.path.join("{music}", "Workshop", "Loud and quiet")
ERRANDS: Final[dict[str, Errand]] = {
    "playlists.arrange": Errand(playlist="Evening mix", choose=("panel.repeats",)),
    "playlists.build": Errand(decade=2010),
    "plex_sidecars": Errand((os.path.join("Beam", "01"),)),
    "media_servers.refresh": Errand(scope="Recent writes"),
    "media_servers.kodi_pictures": Errand(fill=(("toolRunFilter_folder", os.path.dirname(_SONG)),)),
    "research": Errand(("hay loft", "Track 07")),
    "missing_albums": Errand(fill=(("toolRunFilter_artist", "Marlow Finchley"),)),
    "cover_only": Errand(
        fill=(("toolRunFilter_path", _SONG),), choose=("Search covers", _FIRST_COVER)
    ),
    "folder_art": Errand(choose=("folderArtUse",)),
    "look_alikes": Errand(
        check=("refreshDuplicatesButton",),
        choose=("autoDeduplicateButton",),
        apply="lookAlikesApplyButton",
    ),
    "integrity": Errand(("Mixed bag", *_REPAIRS)),
    "integrity_recheck": Errand(check=("integrityRecheckStartButton",)),
    "changed_files": Errand(check=("Compare files",)),
    "final_frames": Errand(_REPAIRS),
    "duration_header": Errand(_REPAIRS),
    "flac_rebuild": Errand(_REPAIRS),
    "mp4_container": Errand(_REPAIRS),
    "audio_leveling": Errand(
        (os.path.join("Workshop", "Loud and quiet"),),
        meddle=(("changes", os.path.join(_LOUD, "01 Whisper.mp3")),),
    ),
    "audio_trim": Errand((os.path.join("Workshop", "Long starts and ends"),)),
    "tempo_key": Errand((os.path.join("Workshop", "Tempo and mood"),)),
    "mood": Errand((os.path.join("Workshop", "Tempo and mood"),)),
    "lossless": Errand(
        (os.path.join("Workshop", "Formats"),),
        meddle=(
            ("renames", os.path.join(_FORMATS, "01 Wave.flac")),
            ("removes", os.path.join(_FORMATS, "02 AIFF.aiff")),
            ("changes", os.path.join(_FORMATS, "04 Apple Lossless.flac")),
        ),
    ),
}
VARIANTS: Final[dict[str, Variant]] = {
    "lossless+replace": Variant(
        "lossless",
        "in place of the originals",
        Errand(
            # Beside the originals of "Formats" there are new files already.
            (os.path.join("Workshop", "Loud and quiet"),),
            pick=(("location", "replace"),),
            meddle=(
                ("renames", os.path.join(_LOUD, "01 Whisper.flac")),
                ("removes", os.path.join(_LOUD, "02 Low Voice.flac")),
                ("changes", os.path.join(_LOUD, "06 Quiet Room.flac")),
            ),
        ),
    ),
}
# How the pages call their buttons; the first one that is there and on is pressed.
_CHECK: Final = ("summary.check_button", "audit_button", "find_button")
_FURTHER: Final = ("next_button", "count_button", "measure_button", "preview_button")
_APPLY: Final = ("bar.apply_button", "apply_button", "trim_button", "write_button")
_UNDO: Final = ("bar.undo_button", "undo_button")


class TooLong(Exception):
    """A tool used up its time."""


class Walk:
    """Drives the open window step by step from a timer."""

    def __init__(self, shown: Any, plan: dict[str, Any], folder: Path) -> None:
        from PySide6.QtCore import QTimer

        self.shown, self.plan, self.folder = shown, plan, folder
        self.music = isolation.active().data / "home" / "Music"
        self.seconds = float(plan["seconds"])
        self.key, self.name, self.number, self.step = "home", "Home", 0, 0
        self._again: set[str] = set()
        self._broken: list[str] = []
        # What a page already said before the walk wrote anything, or was noted for.
        self._known: set[tuple[str, str]] = set()
        # When each message in the corner was first seen, and which had the keyboard in them.
        self._messages: dict[Any, float] = {}
        self._held: set[Any] = set()
        self._inside = False
        self._quiet_since: float | None = None
        self._applied_at = datetime.max.replace(tzinfo=UTC)
        self._beat = self._began = time.monotonic()
        self._limit = float("inf")
        self._told = False
        self._steps = self._all()
        self._wait: Wait | None = None
        self._timer = QTimer(shown, interval=_TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        threading.Thread(target=self._watch, daemon=True).start()

    # One step after the other ---------------------------------------------------------------

    def _watch(self) -> None:
        while True:
            time.sleep(2)
            if time.monotonic() - self._beat > _SILENCE:
                faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
                sys.stderr.flush()
                os._exit(HUNG)

    def _tick(self) -> None:
        self._beat = time.monotonic()
        self.watch_messages()
        if self._inside:
            return
        ready, until = self._wait or (lambda: True, 0.0)
        done = bool(ready())
        late = self._beat > self._limit and not self._told
        if not done and self._beat < until and not late:
            return
        self._inside = True
        try:
            if late:
                self._told = True
                self._wait = self._steps.throw(TooLong())
            else:
                self._wait = next(self._steps)
        except StopIteration:
            self._timer.stop()
            self.shown.close()
        except Exception:
            traceback.print_exc()
            self._timer.stop()
            self.shown.close()
        finally:
            self._inside = False

    def _all(self) -> Steps:
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QCursor

        yield (lambda: False), time.monotonic() + 5
        self.catch_exceptions()
        themes = self.shown.top_bar.theme_switch
        themes.setCurrentIndex(themes.findData(self.plan["theme"]))
        self.shown.resize(self.plan["width"], self.plan["height"])
        # Without a screen the pointer rests in the corner where a message first appears, and a
        # message under the pointer never leaves. An empty place of the top bar is out of its way.
        QCursor.setPos(self.shown.mapToGlobal(QPoint(700, 4)))
        yield self.quiet(20)
        if self.plan["keep"]:
            yield from self.everywhere(note=False)
        for number, key in self.plan["tools"]:
            self.key, self.number, self.step = key, number, 0
            self.name = PLACES.get(key) or self.tool_name(key)
            (self.folder / NOW).write_text(key, encoding="utf-8")
            self._again.clear()
            self._limit, self._told = time.monotonic() + self.seconds, False
            self._began = time.monotonic()
            for _attempt in range(2):
                try:
                    yield from self.place(key) if key in PLACES else self.tool(key)
                    break
                except TooLong:
                    works = self.busy() or "nothing that is known"
                    words = f"Not finished after {self.seconds:.0f} seconds (at work: {works})"
                    self.shoot("too-long", [(2, words)])
                    break
                except Exception:
                    # Once more: what a person does, and the rest of the tool is still seen.
                    self.shoot("error", [(1, _last_line(traceback.format_exc()))])
                    traceback.print_exc()
                    yield from self.leave()
            self._limit = float("inf")
            yield from self.leave()
        (self.folder / NOW).write_text("", encoding="utf-8")

    def leave(self) -> Steps:
        """Close what stands over the window and end what still runs."""

        for _ in range(5):
            dialog = self.dialog()
            if dialog is None:
                break
            dialog.close()
            yield (lambda open_=dialog: self.dialog() is not open_), time.monotonic() + 2
        if self.busy():
            for job in self.jobs():
                if job.active():
                    with contextlib.suppress(Exception):
                        job.cancel()
            yield self.quiet(20)

    def catch_exceptions(self) -> None:
        """What goes wrong in the program is a fault of the step that is walked."""

        before, before_thread = sys.excepthook, threading.excepthook

        def note(kind: type[BaseException], error: BaseException, trace: Any) -> None:
            where = traceback.extract_tb(trace)[-1:] if trace else []
            place = f" ({Path(where[0].filename).name}, line {where[0].lineno})" if where else ""
            self._broken.append(f"{kind.__name__}: {error}{place}")
            traceback.print_exception(kind, error, trace)

        def seen(kind: Any, error: Any, trace: Any) -> None:
            note(kind, error, trace)
            before(kind, error, trace)

        def seen_in_thread(arguments: Any) -> None:
            note(arguments.exc_type, arguments.exc_value, arguments.exc_traceback)
            before_thread(arguments)

        sys.excepthook = seen
        threading.excepthook = seen_in_thread

    # What the window shows --------------------------------------------------------------------

    def tool_name(self, key: str) -> str:
        """The name in the Tools list; for a tab also the words on it."""

        from beatneat.ui.tool_catalog import TOOLS_BY_KEY

        tool, _dot, task = _tool_of(key).partition(".")
        name = TOOLS_BY_KEY[tool].name if tool in TOOLS_BY_KEY else key
        more = [VARIANTS[key].words] if key in VARIANTS else []
        return " · ".join([name, *(str(words) for words in _tab_names(task)), *more])

    @property
    def tools(self) -> Any:
        from beatneat.ui.navigation_map import Workspace

        self.shown.lazy_pages.ensure(Workspace.TOOLS)
        return self.shown.tools_workspace

    def page(self) -> Any:
        """The page a person looks at: a tool's page, or the whole workspace."""

        from beatneat.ui.navigation_map import Workspace

        if self.shown.navigation.currentRow() == Workspace.TOOLS:
            page = self.tools.pages.currentWidget()
            built = getattr(page, "builder", None)  # Build on the Playlists page is a page
            return built if built is not None and built.isVisible() else page
        return self.shown.workspace_stack.currentWidget()

    def dialog(self) -> Any:
        """The window that stands over the main window, or None."""

        from PySide6.QtWidgets import QApplication, QDialog

        modal = QApplication.activeModalWidget()
        if modal is not None and modal is not self.shown:
            return modal
        return next(
            (
                widget
                for widget in QApplication.topLevelWidgets()
                if isinstance(widget, QDialog) and widget.isVisible()
            ),
            None,
        )

    def jobs(self) -> list[Any]:
        return [*self.shown.controller_jobs(), *self.shown.tool_jobs()]

    def busy(self) -> str:
        """What the page or a job of the window works on; "" when nothing runs."""

        for job in self.jobs():
            if job.active():
                return str(job.label)
        page = self.page()
        if getattr(getattr(_server_places(page), "_watch", None), "_job", None) is not None:
            return "the server's job"
        for name in ("busy", "writing", "_running"):
            state = getattr(page, name, False)
            if state() if callable(state) else state is True:
                return name
        run = getattr(page, "_run", None)
        if isinstance(run, dict) and run.get("status") in {"queued", "running"}:
            return str(run["status"])
        for name in ("_runner", "_work", "_reader"):
            if getattr(getattr(page, name, None), "busy", False) is True:
                return name
        return ""

    def quiet(self, seconds: float) -> Wait:
        """Until nothing runs for half a second, or something asks."""

        self._quiet_since = None

        def is_quiet() -> bool:
            if self.dialog() is not None:
                return True
            if self.busy():
                self._quiet_since = None
                return False
            if self._quiet_since is None:
                self._quiet_since = time.monotonic()
            return time.monotonic() - self._quiet_since > _QUIET_SECONDS

        return is_quiet, time.monotonic() + seconds

    def find(self, names: Sequence[str]) -> Any:
        """The first visible button of these names: a part of the page, a name or its words."""

        from PySide6.QtWidgets import QAbstractButton

        page = self.page()
        buttons = page.findChildren(QAbstractButton)
        waiting = None
        for name in filter(None, names):
            part: Any = page
            for word in name.split("."):
                part = getattr(part, word, None)
            if not isinstance(part, QAbstractButton):
                part = next(
                    (
                        button
                        for button in buttons
                        if button.isVisible()
                        and name in (button.objectName(), button.text().replace("&", ""))
                    ),
                    None,
                )
            if part is None or not part.isVisible():
                continue
            if part.isEnabled():
                return part
            waiting = waiting or part
        return waiting

    # Doing things -----------------------------------------------------------------------------

    def press(self, button: Any, seconds: float | None = None) -> Steps:
        """Press a button from outside of this step (it may open a question) and wait."""

        from PySide6.QtCore import QTimer

        QTimer.singleShot(0, button, button.click)
        yield (lambda: False), time.monotonic() + 0.25
        yield self.quiet(self.seconds if seconds is None else seconds)

    def go(self, workspace: int) -> Steps:
        self.shown.navigation.setCurrentRow(workspace)
        yield (lambda: False), time.monotonic() + 0.3
        yield self.quiet(20)

    def select_songs(self, words: Sequence[str]) -> Steps:
        """Select songs in Library, by what their path holds."""

        from PySide6.QtCore import QItemSelectionModel

        from beatneat.ui.navigation_map import Workspace

        yield from self.go(Workspace.LIBRARY)
        table, model = self.shown.library_page.inventory_table, self.shown.inventory_model
        yield (lambda: model.rowCount() > 0), time.monotonic() + 10
        table.clearSelection()
        flags = QItemSelectionModel.SelectionFlag
        for row in range(model.rowCount()) if words else ():
            path = str(model.record_at(row).path)
            if any(word in path for word in words):
                table.selectionModel().select(model.index(row, 0), flags.Select | flags.Rows)
        yield self.quiet(10)

    def use_more(self, name: str) -> Steps:
        """Use an entry of the page's More menu, and answer what it asks."""

        from PySide6.QtCore import QTimer

        menu = getattr(self.page(), "more_menu", None)
        for entry in () if menu is None else menu.actions():
            if entry.objectName() == name:
                menu.aboutToShow.emit()
                if not entry.isEnabled():
                    self.shoot("more-stays-off", [(4, f"More: “{entry.text()}” is off")])
                    return
                QTimer.singleShot(0, entry, entry.trigger)
                yield (lambda: False), time.monotonic() + 0.25
                yield self.quiet(self.seconds)
                yield from self.answer_all("more-question")
                self.shoot("more-used")

    def tick_rows(self, most: int = 3, *, only: bool = False) -> bool:
        """Tick or select a few rows of the page's list, as a person would before Apply.
        ``only``: the others lose their tick."""

        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QTableView

        ticked = 0
        for table in self.page().findChildren(QTableView):
            model = table.model()
            if not table.isVisible() or model is None:
                continue
            box = Qt.ItemDataRole.CheckStateRole
            for row in range(model.rowCount()):
                index = model.index(row, 0)
                has_box = model.flags(index) & Qt.ItemFlag.ItemIsUserCheckable
                if not has_box or model.data(index, box) is None:
                    continue
                if ticked < most:
                    model.setData(index, Qt.CheckState.Checked, box)
                    ticked += 1
                elif only:
                    model.setData(index, Qt.CheckState.Unchecked, box)
            if not ticked and model.rowCount():
                table.selectRow(0)
                ticked += 1
        return bool(ticked)

    def choose_row(self, words: str, *, but: Sequence[str] = ()) -> bool:
        """Select the first row whose song has these words in its name, and none of the others."""

        from PySide6.QtWidgets import QTableView

        for table in self.page().findChildren(QTableView):
            model = table.model()
            if not table.isVisible() or model is None:
                continue
            for row in range(model.rowCount()):
                song = str(model.index(row, 0).data() or "")
                if words in song and not any(other in song for other in but):
                    table.selectRow(row)
                    return True
        return False

    def read_first_row(self) -> Steps:
        """Select the first row, so that the pane beside the list says something."""

        from PySide6.QtWidgets import QTableView

        tables = [
            table
            for table in self.page().findChildren(QTableView)
            if table.isVisible() and table.model() is not None and table.model().rowCount()
        ]
        if tables:
            max(tables, key=lambda table: table.width() * table.height()).selectRow(0)
            yield self.quiet(10)

    def choose_scope(self, wanted: str = "") -> bool:
        """Choose a card of "what to check" when none is chosen: ``wanted``, or the widest one."""

        from PySide6.QtWidgets import QRadioButton

        choices = [
            button
            for button in self.page().findChildren(QRadioButton)
            if button.objectName() == "toolPageScopeButton" and button.isVisible()
        ]
        usable = [button for button in choices if button.isEnabled()]
        if not usable or any(button.isChecked() for button in choices):
            return False
        named = [button for button in usable if button.text() == wanted]
        (named or usable)[-1].click()
        return True

    # The walk ---------------------------------------------------------------------------------

    def place(self, key: str) -> Steps:
        from beatneat.ui.navigation_map import Workspace

        rows = {"home": Workspace.HOME, "activity": Workspace.ACTIVITY}
        yield from self.go(rows.get(key, Workspace.TOOLS))
        if key == "search":
            yield from self.old_names()
            return
        if key == "order":
            yield from self.every_order()
            return
        if key == "tools":
            self.tools.show_list()
        elif key == "checkup":
            self.tools.show_checkup()
        yield self.quiet(self.seconds)
        step = "results" if self.plan["results_only"] else "open"
        self.shoot(step, whole=key == "home")
        yield from self.shoot_the_rest(step)

    def old_names(self) -> Steps:
        """Type each name of an earlier version in the Tools search and open what it finds."""

        for old, stop in OLD_NAMES.items():
            tool, _dot, task = stop.partition(".")
            self.tools.show_list()
            finder = self.tools.list_page.finder
            finder.setText(old)
            yield self.quiet(20)
            results = self.tools.list_page.results
            first = results.matches[0].key if results.matches else "nothing"
            lost = f"“{old}” in the Tools search finds {first} first"
            self.shoot("found", [(1, lost)] if first != tool else ())
            if first != tool:
                continue
            results.rows[0].click()
            yield self.quiet(self.seconds)
            opened = self.task_shown()
            there = " · ".join(str(words) for words in _tab_names(opened))
            words = f"“{old}” in the Tools search opens {there or 'another page'}, not its own tab"
            self.shoot("opened", [(4, words)] if opened != task else ())
            finder.clear()

    def task_shown(self) -> str:
        """The tab that is open on the page, if it has tabs."""

        page = self.tools.pages.currentWidget()
        return getattr(page, "view", "") or getattr(getattr(page, "adapter", None), "task", "")

    def every_order(self) -> Steps:
        """Open every tool right after every other one: the page has to be the tool's own."""

        from beatneat.ui.tool_catalog import TOOL_GROUPS

        tools = [tool for group in TOOL_GROUPS for tool in group.tools]
        self._limit = time.monotonic() + 60 + len(tools) ** 2 * 1.5
        before, wrong = "", dict[str, str]()
        for number in every_pair(len(tools)):
            tool = tools[number]
            self.tools.open_tool(tool.key)
            yield (lambda: False), time.monotonic() + 0.02
            if self.dialog() is not None:
                yield from self.leave()
            said = self.strange(tool)
            if said:
                wrong.setdefault(said, before)
            before = tool.name
        faults = [(1, f"{said} after “{after}”") for said, after in wrong.items()]
        self.shoot("opened", faults)

    def everywhere(self, *, note: bool = True) -> Steps:
        """Open every other page and every tool once more: what a write leaves in BeatNeat's
        records must not make one of them unreadable. ``note``: False before the first write."""

        from beatneat.ui.navigation_map import Workspace
        from beatneat.ui.tool_catalog import TOOL_GROUPS

        self._limit += 120
        places = (
            Workspace.HOME,
            Workspace.LIBRARY,
            Workspace.REVIEW,
            Workspace.DUPLICATES,
            Workspace.ANALYTICS,
            Workspace.ACTIVITY,
        )
        for place in places:
            yield from self.go(place)
            if place is Workspace.ACTIVITY:
                yield from self.read_again()
            self.note_unreadable(place.name.capitalize(), [], note=note)
        yield from self.go(Workspace.TOOLS)
        for tool in (tool for group in TOOL_GROUPS for tool in group.tools):
            self.tools.open_tool(tool.key)
            yield (lambda: False), time.monotonic() + 0.02
            if self.dialog() is not None:
                yield from self.leave()
            said = self.strange(tool)
            self.note_unreadable(str(tool.name), [said] if said else [], note=note)

    def read_again(self) -> Steps:
        self.page()._callbacks.refresh()
        yield self.quiet(20)

    def note_unreadable(self, page: str, said: list[str], *, note: bool) -> None:
        """Keep a picture of a page that says it can't be read, once for each sentence."""

        said += [text for text in self.sentences() if _UNREADABLE.search(text)]
        # The same sentence with another number is not news.
        new = {(page, re.sub(r"\d+", "#", text)) for text in said} - self._known
        self._known |= new
        if new and note:
            stem = re.sub(r"\W+", "-", page).strip("-").casefold()
            self.shoot(f"after-{stem}", [(1, f"{page} afterwards: {said[0]}")])

    def strange(self, tool: Any) -> str:
        """What is wrong with the page that a tool just opened; "" when it is its own."""

        page = self.page()
        broken = [*self._broken]
        self._broken.clear()
        try:
            query = getattr(page, "query", None)
            if callable(query):
                query()  # what Check reads first
        except Exception as error:
            broken.append(f"{type(error).__name__}: {error}")
        if broken:
            return f"“{tool.name}” breaks ({broken[0]})"
        if str(tool.name) not in self.sentences():
            return f"“{tool.name}” opens without its own title"
        return ""

    def open(self, key: str) -> Steps:
        """Open a tool, and go to its tab as a person does: the server, then the task."""

        from PySide6.QtWidgets import QWidget

        tool, _dot, task = _tool_of(key).partition(".")
        self.tools.open_tool(tool)
        yield self.quiet(self.seconds)
        if not task:
            return
        if tool == "playlists":
            self.tools.pages.currentWidget().views.buttons[task].click()
            yield self.quiet(self.seconds)
            return

        def tabs() -> Any:
            rows = self.page().findChildren(QWidget, "mediaServerTabs")
            return next(row for row in rows if row.isVisible())

        tabs().servers.buttons[_server_of(task)].click()
        yield self.quiet(self.seconds)
        tabs().tasks.buttons[task].click()
        yield self.quiet(self.seconds)
        if tabs().value() != task:
            self.shoot("tab-stays-closed", [(1, f"The tab “{self.name}” doesn't open")])

    def tool(self, key: str) -> Steps:
        from beatneat.ui.navigation_map import Workspace

        errand = VARIANTS[key].errand if key in VARIANTS else ERRANDS.get(key, Errand())
        results_only = bool(self.plan["results_only"])
        yield from self.select_songs(errand.songs if results_only else ())
        yield from self.go(Workspace.TOOLS)
        self.tools.show_list()
        yield from self.open(key)
        if not results_only:
            self.shoot("open")
            if errand.songs:
                yield from self.select_songs(errand.songs)
                yield from self.go(Workspace.TOOLS)
                yield from self.open(key)
                self.shoot("songs-selected")
        yield from self.answer_all("question")
        yield from self.fill_in(errand)
        if errand.decade:
            yield from self.choose_decade(errand.decade)
        checked = yield from self.check(errand)
        if results_only:
            self.shoot("results")
            yield from self.shoot_the_rest("results")
            return
        from beatneat.ui.tool_catalog import TOOLS_BY_KEY

        if checked and TOOLS_BY_KEY[_tool_of(key).partition(".")[0]].writes:
            yield from self.change(errand)

    def fill_in(self, errand: Errand) -> Steps:
        for name, text in errand.fill:
            self.fill(name, text.replace("{music}", str(self.music)))
        for name, value in errand.pick:
            picker = getattr(self.page(), name)
            picker.setCurrentIndex(picker.findData(value))
            yield self.quiet(20)

    def fill(self, name: str, text: str) -> None:
        from PySide6.QtWidgets import QLineEdit

        for box in self.page().findChildren(QLineEdit, name):
            box.setText(text)

    def choose_decade(self, decade: int) -> Steps:
        """A recipe for a playlist: one rule, and a name."""

        page = self.page()
        page.rules.add_rule("decade")
        yield self.quiet(20)
        picker = page.rules.decade
        yield (lambda: picker.findData(decade) >= 0), time.monotonic() + 10
        picker.setCurrentIndex(picker.findData(decade))
        page.destination.name.setText("Walk")
        yield self.quiet(20)

    def check(self, errand: Errand) -> Generator[Wait, None, bool]:
        """The page's check and all further steps up to the button that writes."""

        button = self.find(errand.check or _CHECK + _FURTHER)
        if button is None:
            return False
        if self.choose_scope(errand.scope):
            yield self.quiet(20)
        if not button.isEnabled():
            yield from self.connect_plex()
            if self.choose_scope(errand.scope):
                yield self.quiet(20)
        if not button.isEnabled():
            self.shoot("check-stays-off", [(4, "The check can't be started")])
            return False
        yield from self.press(button)
        yield from self.answer_all("check-question")
        if self.busy():
            raise TooLong
        yield from self.read_first_row()
        self.shoot("checked", count=True)
        yield from self.shoot_the_rest("checked")
        for number in range(2, 8):
            further, ready = self.find(_FURTHER), self.find((errand.apply, *_APPLY))
            if further is None or (ready is not None and ready.isEnabled()):
                break
            if not further.isEnabled():
                self.tick_rows()
                yield self.quiet(10)
            if not further.isEnabled():
                break
            yield from self.press(further)
            yield from self.answer_all("check-question")
            yield from self.read_first_row()
            self.shoot(f"checked-{number}")
        return True

    def connect_plex(self) -> Steps:
        """Press "Test & Discover" once: a Plex page asks for it in each session."""

        from beatneat.ui.navigation_map import Workspace

        if "plex" not in self.key or "plex" in self._again:
            return
        self._again.add("plex")
        test = getattr(self.shown.settings_controls, "plex_test_button", None)
        if test is None:
            return
        yield from self.go(Workspace.SETTINGS)
        yield from self.press(test, 30)
        yield from self.answer_all("plex-question")
        yield from self.go(Workspace.TOOLS)

    def choose(self, errand: Errand) -> Steps:
        """What a page wants to know before its Apply is on."""

        if errand.playlist and not self.page().panel.isVisible():
            yield from self.open_playlist(errand.playlist)
        for name in errand.choose:
            button = self.find((name,))
            if name == _FIRST_COVER:
                yield from self.pick_a_cover()
            elif button is not None and button.isEnabled():
                yield from self.press(button)
                yield from self.answer_all("choose-question")
        if errand.choose:
            self.shoot("chosen")
        if errand.one:
            self.tick_rows(1, only=True)
            yield self.quiet(10)
        if errand.more and errand.more not in self._again:
            self._again.add(errand.more)
            yield from self.use_more(errand.more)
            if errand.one:
                self.tick_rows(1, only=True)
                yield self.quiet(10)

    def open_playlist(self, name: str) -> Steps:
        """Open one playlist of the list, as Enter on its row does."""

        page = self.page()
        for row in page.picker.model.rows:
            if row["name"] == name:
                page.picker.opened.emit(str(row["playlist"]))
                break
        yield page.panel.isVisible, time.monotonic() + 30
        yield self.quiet(20)

    def pick_a_cover(self) -> Steps:
        from PySide6.QtWidgets import QListWidget

        def found() -> Any:
            lists = [box for box in self.page().findChildren(QListWidget) if box.isVisible()]
            return next((box for box in lists if box.count() and box.iconSize().width() > 40), None)

        def chosen() -> bool:
            button = self.find(_APPLY)
            return button is not None and button.isEnabled()

        yield found, time.monotonic() + 30
        covers = found()
        if covers is not None:
            covers.setCurrentRow(0)
            covers.itemActivated.emit(covers.item(0))
            yield chosen, time.monotonic() + 15
            yield (lambda: False), time.monotonic() + 1

    def change(self, errand: Errand) -> Steps:
        """Apply: read the question and cancel, then apply, look at Activity and undo."""

        yield from self.choose(errand)
        names = (errand.apply,) if errand.apply else _APPLY
        button = self.find(names)
        if button is None:
            return
        if not button.isEnabled():
            self.tick_rows()
            yield self.quiet(10)
        every = self.find(("Tick all",))
        if not button.isEnabled() and every is not None and every.isEnabled():
            yield from self.press(every)  # a change that takes all rows or none
        if not button.isEnabled():
            self.shoot("apply-stays-off")
            return
        self._applied_at = datetime.now(UTC).replace(microsecond=0)
        yield from self.press(button)
        if self.dialog() is None:
            self.shoot("no-question", [(4, "Apply was on, but no question came: see what it says")])
            yield from self.undo(errand)
            return
        self.shoot("question")
        self.cancel()
        yield (lambda: self.dialog() is None), time.monotonic() + 5
        yield self.quiet(self.seconds)
        button = self.find(names)
        if button is None or not button.isEnabled():
            self.shoot("after-cancel")
            yield from self.choose(errand)
            button = self.find(names)
        if button is None or not button.isEnabled():
            self.shoot("after-cancel", [(4, "After Cancel, Apply is off")])
            return
        self._applied_at = datetime.now(UTC).replace(microsecond=0)
        yield from self.press(button)
        yield from self.answer_all("apply-question", known=True)
        self.shoot("applied")
        yield from self.shoot_the_rest("applied")
        yield from self.undo(errand)

    def undo(self, errand: Errand) -> Steps:
        from beatneat.ui import review_messages as msg
        from beatneat.ui.navigation_map import Workspace

        back = self.takes_back()
        # "Started. Activity shows the progress. Undo is offered here…" promises none in Activity.
        said = [text for text in self.sentences() if not text.startswith("Started.")]
        promised = back and any("Activity" in text and "ndo" in text for text in said)
        yield from self.go(Workspace.ACTIVITY)
        # Activity finds out in the background what can still be undone.
        ready = self.newest_undo if promised else self.is_listed
        yield (lambda: bool(ready())), time.monotonic() + 8
        faults = []
        if not self.is_listed():
            # A look for new rows that fails says nothing: read the list as a filter does.
            yield from self.read_again()
        if msg.ACTIVITY_FEED_READ_ERROR() in self.sentences():
            faults.append((1, "Activity can't be read"))
        elif not self.is_listed():
            faults.append((4, "Activity has no entry for what this tool just did"))
        elif promised and self.newest_undo() is None:
            words = (
                "The tool says its Undo is in Activity too, but the newest change there has none"
            )
            faults.append((4, words))
        self.shoot("activity", faults)
        if self.plan["keep"]:
            offered = self.newest_undo() is not None
            if back and not offered:
                offered = yield from self.undo_in_the_opened_row()
            yield from self.everywhere()
            yield from self.open(self.key)
            button = self.find(_UNDO)
            if back and not offered and (button is None or not button.isEnabled()):
                words = "Its Undo is gone after another tool was open, and Activity has none"
                self.shoot("back-again", [(4, words)])
                yield from self.undo_after_a_check(errand)
            return
        yield from self.go(Workspace.TOOLS)
        if not back:
            return
        for what, path in errand.meddle:
            song = Path(path.replace("{music}", str(self.music)))
            self.choose_row(song.stem)
            yield self.quiet(10)
            yield from self.undo_refused(what, song)
        if errand.meddle:
            self.choose_row("", but=[Path(path).stem for _what, path in errand.meddle])
            yield self.quiet(10)
        button = self.find(_UNDO)
        if button is not None and not button.isEnabled():
            self.tick_rows()
            yield self.quiet(10)
        if button is None or not button.isEnabled():
            waits = any(said.startswith("Started.") for said in self.sentences())
            words = "The work has ended, but the page still says “Started.” and offers no Undo"
            self.shoot("no-undo-here", [(4, words)] if waits else ())
            yield from self.go(Workspace.ACTIVITY)
            button = self.newest_undo()
            if button is None:
                return
        yield from self.press(button)
        yield from self.answer_all("undo-question")
        self.shoot("undone")

    def undo_in_the_opened_row(self) -> Generator[Wait, None, bool]:
        """Whether the newest change in Activity has its Undo inside: one for each file."""

        from PySide6.QtWidgets import QAbstractButton

        rows = [row for row in self.rows() if row.entry.kind != "read"]
        for row in [row for row in rows[:1] if row.entry.at >= self._applied_at]:
            row.set_expanded(True)
            yield self.quiet(20)
            self.shoot("activity-opened")
            buttons = row.findChildren(QAbstractButton)
            return any("undo" in button.objectName().casefold() for button in buttons)
        return False

    def undo_after_a_check(self, errand: Errand) -> Steps:
        """Whether an Undo that a page lost comes back: its latest run, or what a new check says."""

        button = self.find(("Open latest run",))
        if button is not None and button.isEnabled():
            yield from self.press(button)
            yield self.quiet(20)
            self.shoot("latest-run")
        else:
            if errand.songs:
                yield from self.select_songs(errand.songs)
                yield from self.open(self.key)
            yield from self.fill_in(errand)
            yield from self.check(errand)
        button = self.find(_UNDO)
        if button is None or not button.isEnabled():
            self.shoot("undo-lost", [(1, "Its Undo doesn't come back, and Activity has none")])

    def undo_refused(self, what: str, path: Path) -> Steps:
        """Ask for the Undo after another program changed the file, and put the file back."""

        if not path.is_file():
            self.shoot(f"{what}-no-file", [(4, f"{path.name} isn't there")])
            return
        aside = path.with_name(f"{path.stem} (renamed){path.suffix}")
        aside = aside if what == "renames" else self.folder / path.name
        before = path.read_bytes()
        if what == "changes":
            path.write_bytes(before + b"changed by another program")
        else:
            aside.write_bytes(before)
            path.unlink()
        there = sorted(entry.name for entry in path.parent.iterdir())
        button = self.find(_UNDO)
        if button is None or not button.isEnabled():
            self.shoot(f"{what}-undo-off", [(4, "Undo is off")])
        else:
            yield from self.press(button)
            yield from self.answer_all(f"undo-{what}-question")
            self.shoot(f"undo-{what}")
        after = sorted(entry.name for entry in path.parent.iterdir())
        refused = any(text.startswith("Undo changed nothing") for text in self.sentences())
        # An Undo that works brings the original back. It never takes another file away.
        if (refused and after != there) or set(there) - set(after):
            words = f"The Undo changed the folder: {there} became {after}"
            self.shoot(f"undo-{what}-folder", [(1, words)])
        if what != "changes":
            aside.unlink(missing_ok=True)
        if what != "changes" or path.is_file():
            path.write_bytes(before)

    def takes_back(self) -> bool:
        """Whether the page offers an Undo at all."""

        has_undo = getattr(getattr(self.page(), "adapter", None), "has_undo", True)
        return bool(has_undo) and "No Undo" not in self.sentences()

    def sentences(self) -> set[str]:
        from PySide6.QtWidgets import QLabel

        labels = self.page().findChildren(QLabel)
        return {label.text() for label in labels if label.isVisible()}

    def is_listed(self) -> bool:
        """Whether Activity has a entry since the last Apply that is more than a scan."""

        from PySide6.QtWidgets import QFrame

        rows = self.page().findChildren(QFrame, "activityRow")
        return any(row.entry.at >= self._applied_at for row in rows if row.entry.kind != "read")

    def rows(self) -> list[Any]:
        """Activity's rows, from the top."""

        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QFrame

        rows = [row for row in self.page().findChildren(QFrame, "activityRow") if row.isVisible()]
        return sorted(rows, key=lambda row: row.mapTo(self.page(), QPoint()).y())

    def newest_undo(self) -> Any:
        """The Undo of the change that was just made: Activity's first entry that is a change, not
        a scan or a Plex update that followed it. A change from before stays as it is."""

        from PySide6.QtWidgets import QPushButton

        rows = [row for row in self.rows() if row.entry.change or row.entry.undo_operation]
        changes = [row for row in rows[:1] if row.entry.at >= self._applied_at]
        buttons = [button for row in changes for button in row.findChildren(QPushButton)]
        return next(
            (b for b in buttons if "undo" in b.objectName().casefold() and b.isEnabled()), None
        )

    # Questions --------------------------------------------------------------------------------

    def answer_all(self, step: str, *, known: bool = False) -> Steps:
        """Keep a picture of each question that is open now or follows, and say yes to it."""

        for number in range(1, 6):
            dialog = self.dialog()
            if dialog is None:
                break
            if not known or number > 1:
                self.shoot(step if number == 1 else f"{step}-{number}")
            button = self.yes(dialog)
            if button is None or not button.isEnabled():
                self.shoot(f"{step}-no-way-on", [(4, "This window can't be answered with yes")])
                dialog.close()
                yield self.quiet(self.seconds)
                break
            yield from self.press(button)

    def yes(self, dialog: Any) -> Any:
        from PySide6.QtWidgets import QCheckBox, QMessageBox, QPushButton

        for box in dialog.findChildren(QCheckBox, "writeRequiredAcknowledgement"):
            box.setChecked(True)
        named = dialog.findChild(QPushButton, "confirmWriteButton")
        if named is not None:
            return named
        if isinstance(dialog, QMessageBox):
            roles = QMessageBox.ButtonRole
            accepting = {roles.AcceptRole, roles.YesRole, roles.DestructiveRole}
            return next((b for b in dialog.buttons() if dialog.buttonRole(b) in accepting), None)
        return next((b for b in dialog.findChildren(QPushButton) if b.isDefault()), None)

    def cancel(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton

        dialog = self.dialog()
        button = dialog.findChild(QPushButton, "cancelWriteButton")
        QTimer.singleShot(0, dialog, dialog.reject if button is None else button.click)

    # Pictures ---------------------------------------------------------------------------------

    def shoot_the_rest(self, step: str) -> Steps:
        """A second picture of a page that is longer than the window."""

        from scripts.trial import look

        scroll = look.more_below(self.page())
        if scroll is not None:
            scroll()
            yield self.quiet(5)
            self.shoot(f"{step}-below")
            scroll()

    def shoot(
        self,
        step: str,
        faults: Sequence[tuple[int, str]] = (),
        *,
        whole: bool = False,
        count: bool = False,
    ) -> None:
        """Keep the window's picture, what the page says and what is wrong with it."""

        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QColor, QPainter
        from scripts.trial import look

        if self.plan["results_only"] and not step.startswith(("results", "too-long", "error")):
            return
        self.step += 1
        dialog, page = self.dialog(), self.page()
        picture = self.shown.grab()
        root = self.shown if whole else page
        if dialog is not None:
            root = dialog
            over = dialog.grab()
            painter = QPainter(picture)
            painter.fillRect(picture.rect(), QColor(0, 0, 0, 110))
            room = picture.size() - over.size()
            painter.drawPixmap(QPoint(max(0, room.width() // 2), max(0, room.height() // 2)), over)
            painter.end()
        theme = "" if self.plan["theme"] == "light" else "-dark"
        stop = self.key.replace(".", "-").replace("+", "-")
        name = f"{self.number:02}-{stop}-{self.step}-{step}{theme}.png"
        picture.save(str(self.folder / name))
        sight = look.look(root)
        sight.faults += [look.Fault(*fault) for fault in faults]
        sight.faults += self.old_messages(look)
        if dialog is not None:
            if "No change matches." in sight.words:
                words = "The question lists nothing and says “No change matches.”"
                sight.faults.append(look.Fault(look.SILENT, words))
            self.question(dialog, sight, look, undo=step.startswith("undo"))
        sight.faults += [look.Fault(look.BROKEN, words) for words in dict.fromkeys(self._broken)]
        self._broken.clear()
        if dialog is None and step != "error":
            sight.faults += self.strangers(look) + self.refusals(page, look)
        if count and dialog is None:
            everything = [*sight.words, *(button.text for button in sight.buttons)]
            sight.faults += self.miscounted(page, everything, look)
        if not self.plan["results_only"] and self.shown.width() != self.plan["width"]:
            sight.faults.append(
                look.Fault(look.HARD_TO_READ, f"The window is {self.shown.width()} pixels wide")
            )
        record = {
            "number": self.number,
            "tool": self.key,
            "name": self.name,
            "step": step + theme,
            "picture": name,
            "size": [picture.width(), picture.height()],
            "seconds": round(time.monotonic() - self._began, 1),
            **asdict(sight),
        }
        with (self.folder / STEPS).open("a", encoding="utf-8") as steps:
            steps.write(json.dumps(record, ensure_ascii=False) + "\n")

    def strangers(self, look: Any) -> list[Any]:
        """A tool's page that has the title of another tool."""

        from beatneat.ui.navigation_map import Workspace

        here = self.shown.navigation.currentRow() == Workspace.TOOLS
        if self.key in PLACES or not here or self.name.split(" · ")[0] in self.sentences():
            return []
        title = next(iter(look.look(self.page()).words), "")
        return [look.Fault(look.BROKEN, f"The page of “{self.name}” has the title “{title}”")]

    def question(self, dialog: Any, sight: Any, look: Any, *, undo: bool) -> None:
        """What the question before a write has to say: what changes, what stays as it is, and
        whether there is an Undo. The folded part goes into the index too."""

        from PySide6.QtWidgets import QWidget

        panel = dialog.findChild(QWidget, "writeConfirmationPanel")
        spec = getattr(panel, "spec", None)
        if spec is None:
            return
        folded = "\n".join([*spec.steps, *([] if spec.no_undo else [spec.reversibility])])
        sight.words.append(f"[Behind “How this is done”] {folded}")
        if undo:
            return
        everything = " ".join([spec.title, spec.summary, spec.reversibility, folded]).casefold()
        gaps = {
            "The question doesn't list what changes": spec.rows or spec.cover_sections,
            "The question doesn't say what stays unchanged": spec.unchanged,
            "The question doesn't say whether there is an Undo": "undo" in everything,
        }
        sight.faults += [look.Fault(look.SILENT, words) for words, told in gaps.items() if not told]

    def refusals(self, page: Any, look: Any) -> list[Any]:
        """What the page itself says in red."""

        from PySide6.QtWidgets import QFrame

        cards = [card for card in page.findChildren(QFrame, "toolPageOutcome") if card.isVisible()]
        said = [
            card.message_label.text()
            for card in cards
            if getattr(card, "tone", "") == "danger" and hasattr(card, "message_label")
        ]
        label = getattr(page, "message_label", None)
        if label is not None and label.isVisible() and label.property("tone") == "danger":
            said.append(label.text())
        return [
            look.Fault(look.SILENT, f"The page says in red: “{look.short(look.plain(text), 150)}”")
            for text in said
            if text
        ]

    def watch_messages(self) -> None:
        from PySide6.QtWidgets import QApplication

        here = self.shown.toast_host.toasts
        self._messages = {toast: self._messages.get(toast, self._beat) for toast in here}
        focus = QApplication.focusWidget()
        self._held &= set(here)
        self._held |= {
            toast for toast in here if focus is toast or (focus and toast.isAncestorOf(focus))
        }

    def old_messages(self, look: Any) -> list[Any]:
        """The messages in the corner that did not leave by themselves. They go away here, so that
        the next pictures show what is under them."""

        faults = []
        for toast, seen in tuple(self._messages.items()):
            if time.monotonic() - seen < _MESSAGE_SECONDS:
                continue
            held = ": the keyboard was put into it, so its clock stood still"
            words = f"The message “{toast.title_label.text()}” stays over the page"
            faults.append(look.Fault(look.SILENT, words + (held if toast in self._held else "")))
            toast.dismiss()
        return faults

    def miscounted(self, page: Any, everything: list[str], look: Any) -> list[Any]:
        """The heading's count against the rows that are listed."""

        rows = look.rows_of(page)
        heading = getattr(getattr(page, "summary", page), "headline_label", None)
        if rows is None or heading is None or not heading.isVisibleTo(page):
            return []
        said = look.plain(heading.text())
        # "2 files can be repaired" over ten rows is fine when anything here counts the ten.
        if not look.counts_differ([said], rows) or not look.counts_differ(everything, rows):
            return []
        text = f"The heading says “{look.short(said)}”, the list has {rows} rows"
        return [look.Fault(look.SILENT, text)]


def every_pair(count: int) -> list[int]:
    """An order of ``count`` things in which each one comes right after each other one, once."""

    order = [n for i in range(count - 1) for j in range(i + 1, count) for n in (i, j)]
    return [*order, 0] if order else [0] * count


def _tool_of(key: str) -> str:
    """The stop's tool and tab, without the way it is used this time."""

    return key.partition("+")[0]


def _server_places(page: Any) -> Any:
    """What follows the jobs of Media servers, or None on another page."""

    from PySide6.QtCore import QObject

    return page.findChild(QObject, "mediaServerPlaces")


def _server_of(task: str) -> str:
    from beatneat.ui.media_servers_page import SERVERS

    return next(server.key for server in SERVERS if any(t.key == task for t in server.tasks))


def _tab_names(task: str) -> tuple[Any, ...]:
    """The words on the two tabs that lead to a task; nothing for a tool without tabs."""

    if not task:
        return ()
    from beatneat.ui import messages_tools_plex as words
    from beatneat.ui.media_servers_page import SERVERS

    views = {"arrange": words.LISTS_ARRANGE, "build": words.LISTS_BUILD}
    if task in views:
        return (views[task](),)
    return next(
        (
            (server.name if isinstance(server.name, str) else server.name(), item.name())
            for server in SERVERS
            for item in server.tasks
            if item.key == task
        ),
        (),
    )


def _last_line(trace: str) -> str:
    lines = trace.strip().splitlines()
    place = next((line.strip() for line in reversed(lines) if line.lstrip().startswith("File")), "")
    return f"{lines[-1]} ({place})"


def main(arguments: list[str]) -> int:
    data = isolation.active().data
    folder = data / "logs" / FOLDER
    folder.mkdir(exist_ok=True)
    plan = json.loads(arguments[0])
    walks: list[Walk] = []
    log = (data / "logs" / "walk.txt").open("a", encoding="utf-8", buffering=1)
    with log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        try:
            return window.run(
                low="--usual-rights" not in arguments,
                window=True,
                opened=lambda shown: walks.append(Walk(shown, plan, folder)),
            )
        except Exception:
            traceback.print_exc()
            return 1


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    raise SystemExit(main(sys.argv[1:]))
