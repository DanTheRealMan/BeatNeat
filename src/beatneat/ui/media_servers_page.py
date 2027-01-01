"""Tools > Media servers: one tool with a tab for each server (0.9.9).

It takes in Other media servers, Kodi library, Kodi album covers, Kodi playlists and JRiver
playlists. Each task keeps its own adapter (``media_servers_tool``, ``kodi_*_tool`` and
``jriver_playlists_tool``) with its own checks, plan, confirmation and Undo; nothing here sends or
writes anything.

* ``MediaServersHome`` is the tool the catalog names: the Overview, which reads what BeatNeat saved
  about each server and what waits for it, without asking any server.
* ``ServerTabs`` are the two rows under the title: the servers, and the tasks of the chosen one.
* ``ServerPlaces`` puts the tabs on the shared tool page and opens the chosen task there. It keeps
  each task's adapter while the page lives, and the Kodi device from one task to the next. Each
  task shows its own last check (``application/server_checks``).

A caller opens a task with ``open_tool("media_servers", filters={"task": KODI_CLEAN})``; the keys
of the tools that became tasks do the same (``tool_catalog.TOOL_ALIASES``).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, cast

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.media_server_health import MediaServerHealth, read_media_server_health
from beatneat.application.server_checks import (
    NOTHING_SET_UP,
    read_task_checks,
    save_check_servers,
    servers_on,
    waiting_summary,
)
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.ui_state_repository import ToolAuditRepository
from beatneat.messages import Message
from beatneat.ui import messages_tools_plex as notes
from beatneat.ui import review_messages as words
from beatneat.ui.server_job_watch import JobEnd, JobWatch, job_end
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_common import entries, mapping
from beatneat.ui.tool_left_open import UNREACHABLE
from beatneat.ui.tool_model import (
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolFilter,
    ToolRow,
)
from beatneat.ui.tool_status_line import ago
from beatneat.ui.write_confirmation import WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.ui.tool_page_view import ToolPageView
    from beatneat.ui.tool_run import ToolRunPage
    from beatneat.ui.tool_status_line import Tone

# The filter that names the task, and its values.
TASK: Final = "task"
OVERVIEW: Final = "overview"
REFRESH: Final = "refresh"
KODI_COVERS: Final = "kodi_covers"
KODI_PLAYLISTS: Final = "kodi_playlists"
KODI_PICTURES: Final = "kodi_pictures"
KODI_CLEAN: Final = "kodi_clean"
JRIVER_PLACES: Final = "jriver_places"


@dataclass(frozen=True, slots=True)
class _Task:
    key: str
    name: Message
    tip: Message
    # A warning that stays in view while the task is open, before anything is checked.
    warning: Message | None = None


@dataclass(frozen=True, slots=True)
class _Server:
    """A tab. A program's own name is never translated."""

    key: str
    name: Message | str
    tip: Message
    tasks: tuple[_Task, ...]


SERVERS: Final[tuple[_Server, ...]] = (
    _Server(
        "all",
        words.SERVERS_ALL,
        words.SERVERS_ALL_TIP,
        (
            _Task(OVERVIEW, words.SERVERS_OVERVIEW, words.SERVERS_OVERVIEW_TIP),
            _Task(REFRESH, words.SERVERS_REFRESH, words.SERVERS_REFRESH_TIP),
        ),
    ),
    _Server(
        "kodi",
        "Kodi",
        words.SERVERS_KODI_TIP,
        (
            _Task(KODI_COVERS, words.KODI_COVERS, words.KODI_COVERS_TIP),
            _Task(KODI_PLAYLISTS, words.KODI_PLAYLISTS, words.KODI_PLAYLISTS_TIP),
            _Task(KODI_PICTURES, words.KODI_PICTURES, words.KODI_PICTURES_TIP),
            _Task(KODI_CLEAN, words.KODI_CLEAN, words.KODI_CLEAN_TIP, words.KODI_CLEAN_BAND),
        ),
    ),
    _Server(
        "jriver",
        "JRiver",
        words.SERVERS_JRIVER_TIP,
        (_Task(JRIVER_PLACES, words.JRIVER_PLACES, words.JRIVER_PLACES_TIP),),
    ),
)
_SERVER_OF: Final = {task.key: server for server in SERVERS for task in server.tasks}
_TASKS: Final = {task.key: task for server in SERVERS for task in server.tasks}

# How many names a line lists.
_NAMED: Final = 5
# What a saved answer means. Lidarr's are about its tag settings; the rest are shared.
_ANSWERED: Final = frozenset({"ok", "clear", "checked", "shared_library", "reachable"})
# The answers that say nothing against "Nothing waits": all is well, a request was taken, the
# last write was in none of its folders, or changes wait (they are counted).
_CLEAR: Final = _ANSWERED | {"accepted", "deferred", "waiting", "already_waiting", "unmapped"}
# What a test of the connection doesn't see: a server can answer it and still have missed a
# request, or have a scan or a setting to look at.
_NOT_TESTED: Final = frozenset(
    {
        "failed",
        "partial",
        "refused",
        "tag_settings",
        "startup_scan",
        "scan_problem",
        "history_not_carried",
    }
)
# A server that answered, and something is wrong with it.
_TROUBLE: Final = _NOT_TESTED | {"warning", "version_not_tested", "too_old"}
_ANSWERS: Final[dict[str, Message]] = {
    "accepted": words.TOOL_RECEIPT_ACCEPTED,
    "deferred": words.TOOL_RECEIPT_DEFERRED,
    "not_configured": words.TOOL_RECEIPT_NOT_CONFIGURED,
    "disabled": words.TOOL_RECEIPT_OFF,
    "unmapped": words.TOOL_RECEIPT_NONE,
    "credential_missing": words.TOOL_RECEIPT_CREDENTIAL_MISSING,
    "credential_rejected": words.HOME_NEEDS_SETUP,
    "partial": words.TOOL_RECEIPT_PARTIAL,
    "failed": words.TOOL_RECEIPT_FAILED,
    "warning": words.TOOL_RECEIPT_WARNING,
    "unknown": words.TOOL_RECEIPT_UNKNOWN,
    "unavailable": words.TOOL_RECEIPT_UNAVAILABLE,
    "not_answering": words.TOOL_RECEIPT_UNAVAILABLE,
    "unreachable": words.TOOL_RECEIPT_UNAVAILABLE,
    "timeout": words.TOOL_RECEIPT_UNAVAILABLE,
    "missing_credential": words.TOOL_RECEIPT_CREDENTIAL_MISSING,
    "waiting": words.SERVERS_HAS_WAITING,
    "already_waiting": words.TOOL_RECEIPT_ALREADY_WAITING,
    "refused": words.TOOL_RECEIPT_REFUSED,
    "version_not_tested": words.HOME_UNTESTED,
    "too_old": words.HOME_NEEDS_UPDATE,
    "tag_settings": words.HOME_CHECK_SETTINGS,
    "startup_scan": words.HOME_CHECK_SETTINGS,
    "certificate_changed": words.HOME_CERTIFICATE,
    "scan_problem": words.HOME_SCAN_PROBLEM,
    "history_not_carried": words.HOME_NO_HISTORY_TRANSFER,
}


def answer_words(server: str, state: str) -> str:
    """What a server answered. "ok" from Lidarr is about its tag settings, from any other
    server that nothing was wrong."""

    if state in _ANSWERED:
        if server.casefold() != "lidarr":
            return words.SERVERS_ANSWERED()
        return (words.TOOL_RECEIPT_CLEAR if state == "clear" else words.TOOL_RECEIPT_OK)()
    return _ANSWERS.get(state, words.TOOL_RECEIPT_CHECK)()


def file_and_folder(path: str) -> tuple[str, str]:
    """A path as a server writes it (``smb://``, ``/``, ``C:\\``), split at its last separator."""

    at = max(path.rfind("/"), path.rfind("\\"))
    return path[at + 1 :] or path, path[: at + 1].rstrip("/\\") if path[at + 1 :] else ""


def kodi_devices(settings: object) -> tuple[str, ...]:
    """The names of the Kodi devices that are on, in the order of Settings."""

    devices = getattr(settings, "media_server_kodi", ())
    return tuple(dict.fromkeys(str(device.label) for device in devices if device.enabled))


# A reason of its own why a check has no answer for an item (``tool_left_open`` has the others).
OUTSIDE: Final = "outside_shared_folders"
NEVER: Final = "never_checked"


class ServerTask:
    """What every task of the tool has in common."""

    name = words.SERVERS_NAME.text
    page_style = "scope"
    subtitle = words.SERVERS_SUBTITLE.text
    help_topic = "media-servers"
    why_column = ""  # the detail pane says why
    takes_query = True
    full_tool_key = "media_servers_settings"
    full_tool_label = words.SERVERS_SET_UP.text
    task: str = OVERVIEW

    @property
    def connection_setting(self) -> str:
        """All servers starts at the first connection in the shared section."""
        server = _SERVER_OF[self.task].key
        return "media_server_jellyfin" if server == "all" else f"media_server_{server}"

    # A change that takes everything its check listed or nothing: what stands beside Apply, which
    # is off, until every row is ticked.
    takes_all: Message | None = None
    # The confirmation of the list that was sent, until a check brings a new list.
    _sent: str | None = None
    # 0.9.9: what the last check left open. ``unread``, {reason: count}: it has no answer for
    # them (a server that is silent, a folder nobody shares). ``unsolved``: they are not right,
    # and this page can't put them right.
    unread: Mapping[str, int] = MappingProxyType({})
    unsolved: int = 0
    _compared = True
    reason_words: Mapping[str, Message] = MappingProxyType(
        {OUTSIDE: words.SERVERS_OUTSIDE, NEVER: words.SERVERS_NEVER}
    )

    def ended(
        self,
        outcome: AuditOutcome,
        *,
        unread: Mapping[str, int] | None = None,
        unsolved: int = 0,
        compared: bool = True,
    ) -> AuditOutcome:
        """The outcome of a check, with what it left open. ``compared``: whether it could look at
        anything at all."""

        self.unread = {reason: n for reason, n in (unread or {}).items() if n > 0}
        self.unsolved, self._compared = unsolved, compared
        return replace(outcome, unread_reasons=self.unread, unsolved=unsolved)

    def nothing_found(self, clear: Message) -> str:
        """The heading of a check that found nothing to change: ``clear`` ("Nothing to clean")
        only when everything of its scope was compared and is right."""

        if not self.unread and not self.unsolved:
            return clear()
        return (words.SERVERS_REST if self._compared else words.SERVERS_NOTHING_READ)()

    def open_text(self, found: int, _checked: int, left: str) -> str:
        """The heading of a check that left something open (``left``: the numbers)."""

        return f"{self.found_text(found).rstrip('.')} \u00b7 {left}"

    def found_text(self, found: int) -> str:
        raise NotImplementedError

    def apply_blocker(self, rows: Sequence[ToolRow], total: int) -> str:
        if self._sent is not None:
            return words.SERVERS_SENT()
        return "" if self.takes_all is None or len(rows) == total else self.takes_all()

    def job_ended(self, page: ToolRunPage, run: Mapping[str, Any]) -> JobEnd:
        """What the page says when the job of its last Apply ended or paused."""

        return job_end(page, run)

    def place(self) -> tuple[str, str]:
        """The task as a place for Back and Forward: its key, and its name with its tabs."""

        server = _SERVER_OF[self.task]
        tab = (server.name,) if isinstance(server.name, str) else ()
        names = (words.SERVERS_NAME(), *tab, _TASKS[self.task].name())
        return self.task, " > ".join(names)


class KodiTask(ServerTask):
    """A task for one Kodi: which device, from Settings or typed."""

    # Whether one check can cover every device.
    every_device = False
    other_filters: tuple[ToolFilter, ...] = ()
    filters: tuple[ToolFilter, ...] = ()

    def __init__(self, devices: Sequence[str] = ()) -> None:
        self.set_devices(devices)

    def set_devices(self, devices: Sequence[str]) -> None:
        """Offer these devices. Without any the name is typed: this window may not know them."""

        if devices:
            every = ((words.KODI_EVERY(), ""),) if self.every_device else ()
            device = ToolFilter(
                "device",
                words.KODI_DEVICE.text,
                kind="choice",
                choices=(*every, *((name, name) for name in devices)),
                choices_are_data=True,
                tooltip=words.KODI_DEVICE_CHOICE_TIP.text,
            )
        else:
            device = ToolFilter(
                "device",
                words.KODI_DEVICE.text,
                placeholder=(
                    words.KODI_EVERY if self.every_device else words.KODI_DEVICE_HINT
                ).text,
                tooltip=words.KODI_DEVICE_TIP.text,
            )
        self.filters = (device, *self.other_filters)

    def scope_text(self, query: Mapping[str, Any]) -> str:
        nobody = words.KODI_EVERY if self.every_device else words.TOOL_PAGE_FACT_CHOOSE
        return device_of(query) or nobody()


@dataclass(frozen=True, slots=True)
class StartedJob:
    """The job of Activity that an Apply started (``ApplyOutcome.context``)."""

    run_id: str


class CheckControls:
    """Progress and Stop for a check that the service, or a run on the server, does in steps, and
    how far it came. The steps' own words are left out: they name playlists and folders in
    English."""

    def __init__(self, progress: Progress, is_cancelled: Callable[[], bool]) -> None:
        self.is_cancelled = is_cancelled
        self.done = self.total = 0
        self._report = progress

    def progress(self, done: int, total: int, _step: str) -> None:
        self.done, self.total = done, total
        self._report(done, total, "")

    def hooks(self, _kind: str) -> dict[str, Any]:
        return {"progress": self.progress, "is_cancelled": self.is_cancelled}

    def stopped(self) -> AuditOutcome:
        """A check that was stopped before it had a list."""

        return AuditOutcome(
            (), "The check was stopped", "", 0, cancelled=True, read=self.done, total=self.total
        )


def first_names(names: Sequence[str]) -> str:
    """The first few names, and a sign that there are more."""

    return ", ".join(names[:_NAMED]) + (" \u2026" if len(names) > _NAMED else "")


def was_stopped(result: Mapping[str, Any]) -> bool:
    """A check that ended at Stop: the service says so, and so does a cancelled run."""

    return result.get("status") == "stopped" or result.get("cancelled") is True


def kodi_said(reason: str, *, password: bool = False) -> str:
    """Why Kodi could not be read: its own reason first, then what to look at."""

    return (words.KODI_PASSWORD if password else words.KODI_NO_ANSWER)(reason=reason).strip()


def device_of(query: Mapping[str, Any] | None) -> str:
    return str(mapping(query).get("device") or "").strip()


class ServerTabs(QWidget):
    """The servers, and under them the tasks of the chosen one. Exactly one task is open.

    The page reads it like the cards of a scope: ``value()`` is the open task, and a caller
    chooses one with ``set_value``."""

    chosen = Signal(str)

    def __init__(self, task: str) -> None:
        super().__init__()
        self.setObjectName("mediaServerTabs")
        # A scope's cards by their value: these tabs name themselves (``adapter.scope_text``).
        self.cards: dict[str, Any] = {}
        self._task = task
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        server = _SERVER_OF[task]
        self.servers = CountChips(
            [
                CountChip(
                    item.key,
                    item.name if isinstance(item.name, str) else item.name(),
                    item.tip(),
                )
                for item in SERVERS
            ]
        )
        self.servers.lines = 0
        self.servers.adapt()
        self.servers.setAccessibleName(words.SERVERS_TABS())
        self.servers.set_value(server.key)
        self.tasks = CountChips(
            [CountChip(item.key, item.name(), item.tip()) for item in server.tasks],
            lines=1 if server.key == _SERVER_OF[KODI_CLEAN].key else 2,
            caption=words.DIR_TASK(),
        )
        self.tasks.setAccessibleName(words.SERVERS_TASKS())
        self.tasks.set_value(task)
        self.servers.chosen.connect(self._server_chosen)
        self.tasks.chosen.connect(self.chosen)
        column.addWidget(self.servers)
        column.addWidget(self.tasks)
        self.warning: QLabel | None = None
        if (warning := _TASKS[task].warning) is not None:
            self.warning = QLabel(warning())
            self.warning.setObjectName("mediaServerWarning")
            self.warning.setProperty("tone", "danger")
            self.warning.setTextFormat(Qt.TextFormat.PlainText)
            self.warning.setWordWrap(True)
            self.warning.setAccessibleName(warning())
            column.addWidget(self.warning)

    def value(self) -> str:
        return self._task

    def set_value(self, task: str) -> None:
        if task in _TASKS and task != self._task:
            self.chosen.emit(task)

    def _server_chosen(self, key: str) -> None:
        if key != _SERVER_OF[self._task].key:
            self.chosen.emit(next(server for server in SERVERS if server.key == key).tasks[0].key)

    def show_open(self) -> None:
        """The chosen task did not open: mark the one that is."""

        self.servers.set_value(_SERVER_OF[self._task].key)
        self.tasks.set_value(self._task)

    def focused_row(self) -> str:
        """The row that has the keyboard's focus ("servers", "tasks" or "")."""

        focus = QApplication.focusWidget()
        for name, row in (("servers", self.servers), ("tasks", self.tasks)):
            if focus is not None and row.isAncestorOf(focus):
                return name
        return ""

    def focus_row(self, name: str) -> None:
        row = self.servers if name == "servers" else self.tasks
        (row.menu if row.menu.isVisible() else row.buttons[row.value()]).setFocus(
            Qt.FocusReason.OtherFocusReason
        )


@dataclass(frozen=True)
class RefreshAnswers:
    receipts: tuple[str, ...]
    replies: Mapping[str, str]

    def updated(self, row: ToolRow) -> ToolRow:
        if row.key not in self.receipts:
            return row
        payload = mapping(row.payload)
        answers = [
            (name, self.replies.get(name, words.SERVERS_NO_ANSWER_YET()))
            for name in payload.get("mapped_servers", ())
        ]
        return replace(row, payload={**payload, "answers": answers})


class ServerPlaces(QObject):
    """Which task the page shows. A child of the page, so it lives and ends with it."""

    def __init__(self, page: ToolRunPage) -> None:
        super().__init__(page)
        self.setObjectName("mediaServerPlaces")
        self._page = page
        self._tools: dict[str, Any] = {}
        self._tabs: ServerTabs | None = None
        self._watch = JobWatch(page)
        self._starter = TaskRunner(page)
        self._starter.succeeded.connect(self._started)
        self._starter.failed.connect(self._not_started)
        # The Kodi that goes along, and whether every one was chosen where that can be.
        self._device = ""
        self._every = False
        self._opened_with = ""
        # When the running check began, and the servers that were on then. Tools saves its result
        # before ``_checked`` runs.
        self._since = datetime.now(UTC)
        self._on: frozenset[str] | None = None
        page.busy_changed.connect(self._busy)
        page.audited.connect(self._checked)

    @Slot(bool)
    def _busy(self, busy: bool) -> None:
        factory = self._page._session_factory
        if not busy or factory is None:
            return
        self._since, self._on = datetime.now(UTC), frozenset()
        with suppress(SQLAlchemyError), factory() as session:
            self._on = servers_on(session)

    @Slot(str, int, str)
    def _checked(self, key: str, _found: int, _summary: str) -> None:
        """Note which servers the check that Tools just saved was for."""

        factory, tool = self._page._session_factory, cast(object, self._page.adapter)
        if factory is None or not isinstance(tool, ServerTask):
            return
        try:
            with factory() as session:
                saved = ToolAuditRepository(session).load_all().get(key)
            if saved is None or saved.at < self._since:
                return  # Tools kept the check before this one, or may not write
            with factory.begin() as session:
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                device = device_of(self._page._checking[1])
                save_check_servers(session, key, self._since, device, among=self._on)
        except SQLAlchemyError:
            return  # Tools says "Not checked" then
        tools = getattr(self._page.window(), "tools_workspace", None)
        if tools is not None:
            tools.refresh_states()

    @classmethod
    def of(cls, page: ToolRunPage) -> ServerPlaces:
        found = page.findChild(QObject, "mediaServerPlaces")
        return found if isinstance(found, ServerPlaces) else cls(page)

    def attach(self, tool: Any) -> None:
        """Put the tabs on the page that just opened ``tool``, under its title. The page removes
        them with the tool's filters when it opens another tool."""

        view = cast("ToolPageView", self._page._view)  # a redesigned page has one
        self._tools[tool.task] = tool
        self._tabs = tabs = ServerTabs(tool.task)
        tabs.chosen.connect(self.show)
        view._scope_widgets.append(tabs)
        view.cards[TASK] = cast(Any, tabs)
        content = cast(QWidget, view.shell.page_scroll.widget())
        column = cast(QVBoxLayout, content.layout())
        column.insertWidget(1, tabs)
        tabs.show()  # at once: a widget added to a layout in view waits for the next event
        if callable(build := getattr(tool, "result_note", None)):
            # What the person has to say about a result before Apply stands above its list.
            note = build(self._page)
            view._scope_widgets.append(note)
            column.insertWidget(column.indexOf(view.shell.summary) + 1, note)
        if tool.task == REFRESH:
            self._page.set_filter_values({"scope": "recent"})
        if getattr(tool, "apply_kind", "write") == "read":
            tool.on_applied = self._applied
        if getattr(tool, "audit_uses_writer", False):
            tool.audit_blocker = self._check_blocker
        if tool.task == OVERVIEW and self._last_check(OVERVIEW) is None:
            # Tools read the last check under the tool's key: before 0.9.9 that was the refresh's.
            self._page.note_label.setText(words.TOOL_RUN_RUN_NOTE())

    def scan_requested(self, result: ApplyOutcome) -> None:
        """Follow a scan independently of the earlier cover save and its Undo."""
        if isinstance(result.context, StartedJob):
            self._watch.follow(result.context.run_id)
        elif self._page._view is not None:
            self._page._view.done = False

    def _applied(self, result: ApplyOutcome) -> None:
        """A task asked a server for something, or started a job for it. Nobody knows yet what
        became of its rows, so none keeps its tick (the page does that only for a write of its
        own). The page tells how the job ends."""

        self._page.set_checked([])
        if isinstance(result.context, RefreshAnswers):
            page = self._page
            page.note_label.setText(notes.SERVERS_EARLIER(note=page._read_note))
            page._rows = tuple(result.context.updated(row) for row in page.rows)
            page._fill_table()
            if page._view is not None:
                page._view.show_row(page._selected_row())
        if isinstance(result.context, StartedJob):
            self._watch.follow(result.context.run_id)

    @property
    def starting(self) -> bool:
        return self._starter.busy

    def start_job(self, tool: Any, start: Callable[[Any], str], said: str) -> None:
        """Start a job that needs no new question (a stopped one goes on), with whoever writes.
        The page then says ``said`` and follows the job."""

        factory = self._page._writer_for(tool)
        self._starter.start(said, lambda _progress: start(factory()))

    def _started(self, said: str, run_id: object) -> None:
        if not run_id:
            self._not_started(said, words.SERVERS_NOT_STARTED())
            return
        self._say(said, "neutral")
        self._watch.follow(str(run_id))

    def _not_started(self, _said: str, why: str) -> None:
        self._say(why, "danger")

    def _say(self, text: str, tone: Tone) -> None:
        cast("ToolPageView", self._page._view).shell.outcome.show_outcome(text, tone)

    def _check_blocker(self) -> str | None:
        """A check that keeps its list for a later Clean or refresh needs whoever writes: this
        window, or the server. When another program writes, a click asks about it, as at Apply."""

        from beatneat.ui.write_access_question import SameClick

        page = self._page
        blocker = page._page_write_blocker
        if blocker is None:
            return None
        return blocker("check Kodi", SameClick(page.audit, page._clicked, "Check"))

    def _last_check(self, task: str) -> tuple[datetime, str] | None:
        """The task's own last check, None when there is none that still counts."""

        factory = self._page._session_factory
        if factory is None:
            return None

        from beatneat.ui.tool_run import audit_key

        record = read_task_checks(factory).get(audit_key(self._tool(task)))
        return None if record is None else (record.at, record.summary)

    def _keep_device(self) -> None:
        """Remember the Kodi of the task that is left. "Every Kodi device" stays chosen where a
        task offers it, until another device is chosen by hand."""

        tool: Any = self._page.adapter
        chosen = str(self._page.filter_value("device") or "")
        if not isinstance(tool, KodiTask):
            return
        if tool.every_device and not chosen:
            self._every = True
        elif chosen and not (self._every and chosen == self._opened_with):
            self._device, self._every = chosen, False

    def show(self, task: str) -> None:
        """Open a task on the page. Nothing changes while the page works or asks."""

        page, tabs = self._page, self._tabs
        if page.busy or page.confirming:
            if tabs is not None:
                tabs.show_open()
            return
        row = tabs.focused_row() if tabs is not None else ""
        self._keep_device()
        tool = self._tool(task)
        kodi: KodiTask | None = tool if isinstance(tool, KodiTask) else None
        if kodi is not None:
            kodi.set_devices(kodi_devices(getattr(page.window(), "_user_settings", None)))
        page.open_tool(tool, last_audit=self._last_check(task))
        if page.adapter is not tool:
            return
        if task != OVERVIEW:  # the Overview puts them there itself: Tools opens it, too
            self.attach(tool)
        if kodi is not None:
            every = kodi.every_device and self._every
            if self._device and not every:
                page.set_filter_values({"device": self._device})
            self._opened_with = str(page.filter_value("device") or "")
        if row and self._tabs is not None:
            self._tabs.focus_row(row)
        if (tools := getattr(page.window(), "tools_workspace", None)) is not None:
            tools.place_changed.emit()  # each task is a place of its own for Back and Forward

    def _tool(self, task: str) -> Any:
        if task not in self._tools:
            self._tools[task] = _make(task)
        return self._tools[task]


def _make(task: str) -> Any:
    """A task's adapter. Its module loads with the first use of the task."""

    if task == REFRESH:
        from beatneat.ui.media_servers_tool import MediaServersTool

        return MediaServersTool()
    if task in {KODI_CLEAN, KODI_PICTURES}:
        from beatneat.ui.kodi_library_tool import KodiCachedPicturesTool, KodiLibraryTool

        return KodiLibraryTool() if task == KODI_CLEAN else KodiCachedPicturesTool()
    if task == KODI_COVERS:
        from beatneat.ui.kodi_album_cover_tool import KodiAlbumCoverTool

        return KodiAlbumCoverTool()
    if task == KODI_PLAYLISTS:
        from beatneat.ui.kodi_playlist_tool import KodiPlaylistTool

        return KodiPlaylistTool()
    if task == JRIVER_PLACES:
        from beatneat.ui.jriver_playlists_tool import JRiverPlaylistsTool

        return JRiverPlaylistsTool()
    return MediaServersHome()


def _saved_health(service: Any) -> tuple[MediaServerHealth, ...]:
    """What BeatNeat saved about every server that is on. No server is asked."""

    with service.session_factory() as session:
        settings = UserSettingsRepository(session).load()
    return read_media_server_health(settings, service.paths.data_dir, each_device=True)


def _never(server: MediaServerHealth) -> bool:
    """Whether BeatNeat has not talked to this server yet: it did nothing wrong."""

    return server.checked_at is None


def _silent(server: MediaServerHealth) -> bool:
    """Whether this server did not answer the last time it was asked."""

    return not _never(server) and server.state not in _CLEAR | _TROUBLE


def _name(server: MediaServerHealth) -> str:
    """A server as the Overview names it: each Kodi with its own name."""

    return f"{server.label} \u00b7 {server.device}" if server.device else server.label


@dataclass(frozen=True, slots=True)
class _Waits:
    """What waits for a server: ``count`` changes, whether one stopped halfway (``unfinished``),
    and the playlists that miss songs because of it (``short``)."""

    count: int = 0
    unfinished: bool = False
    short: tuple[str, ...] = ()

    @classmethod
    def of(cls, document: Mapping[str, Any], device: str = "") -> _Waits:
        items = entries(document.get("items"))
        count = int(document.get("change_count") or 0)
        if device:
            items = [item for item in items if str(item.get("device") or "Kodi") == device]
            count = sum(int(item.get("change_count") or 0) for item in items)
        short = tuple(str(name) for name in document.get("unfinished_playlists") or ())
        halfway = any(item.get("state") in {"paused", "stopped"} for item in items)
        return cls(count, bool(short) or halfway, short)


class MediaServersHome(ServerTask):
    """The Overview: every server that is on, its last answer and what waits for it."""

    key = "media_servers"
    description = words.SERVERS_START.text
    start_text = words.SERVERS_START.text
    touches = ("reads",)
    # What the tool's tasks change together, for the Tools list.
    tool_touches = ("server", "files")
    writes = False
    has_undo = False
    noun = "server"
    cancellable = False
    columns = (
        words.SERVERS_SERVER.text,
        words.SERVERS_ANSWER.text,
        words.SERVERS_WAITS.text,
        words.SERVERS_HERE.text,
    )
    column_widths = (120, 220, 320, 240)

    def __init__(
        self, read_health: Callable[[Any], tuple[MediaServerHealth, ...]] = _saved_health
    ) -> None:
        self._read_health = read_health
        # Whether the last check found a server that is on, one that was asked before, and a change
        # that isn't finished (the heading says so).
        self._any = self._asked = True
        self._unfinished = False

    def build_picture_panel(self, page: ToolRunPage) -> None:
        """The page calls this last when it opens the tool: the tabs go on it. The table says
        all there is, so it has no detail pane."""

        ServerPlaces.of(page).attach(self)

    def scope_text(self, _query: Mapping[str, Any]) -> str:
        return words.SERVERS_SCOPE()

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        del query
        saved = self._read_health(service)
        checked = []
        for index, server in enumerate(saved):
            if is_cancelled():
                return AuditOutcome((), "", "", 0, cancelled=True)
            progress(index, len(saved), notes.SERVERS_ASKING(name=_name(server)))
            try:
                if server.label == "Kodi":
                    state = service.test_kodi(device=server.device or None)["status"]
                elif server.label == "JRiver":
                    state = service.test_jriver()["status"]
                else:
                    state = service.test_stored_credential(server.label.casefold()).status
                    if server.label == "Lidarr" and state in _ANSWERED:
                        # Its line is about its tag settings. Their check comes second: without
                        # a shared folder it asks nobody.
                        state = service.check_lidarr_tag_settings()["status"]
            except (ValueError, RuntimeError, OSError):
                state = "not_answering"
            if (
                state in _ANSWERED
                and server.state in _NOT_TESTED
                and server.label not in {"Jellyfin", "Emby"}
            ):
                checked.append(server)  # still so, as far as anybody knows
                continue
            checked.append(replace(server, state=str(state), checked_at=datetime.now(UTC)))
        servers = tuple(checked)
        progress(len(saved), len(saved), "")
        self._any, self._unfinished = bool(servers), False
        self._asked = not all(map(_never, servers))
        if not servers:
            return self.ended(AuditOutcome((), NOTHING_SET_UP, words.SERVERS_NONE_NOTE(), 0))
        waiting = mapping(mapping(service.media_servers_waiting()).get("servers"))
        rows_of = Counter(server.label for server in servers)
        waits = [
            _Waits.of(
                mapping(waiting.get(server.label.casefold())),
                server.device if rows_of[server.label] > 1 else "",
            )
            for server in servers
        ]
        rows: list[ToolRow] = []
        for server, item, last in zip(servers, waits, saved, strict=True):
            row = self._row(server, item, last)
            # Two devices can have one name.
            taken = sum(other.cells[0] == row.cells[0] for other in rows)
            rows.append(replace(row, key=f"{row.key} {taken + 1}") if taken else row)
        # Each program's own number: changes can wait for a Kodi that is off now.
        total = sum(
            int(mapping(waiting.get(label.casefold())).get("change_count") or 0)
            for label in rows_of
        )
        never = [_name(server) for server in servers if _never(server)]
        silent = [
            _name(server)
            for server, row in zip(servers, rows, strict=True)
            if row.unread and not _never(server)
        ]
        unclear = [
            _name(server)
            for server, row in zip(servers, rows, strict=True)
            if not _never(server)
            and (
                _silent(server)
                or server.state in _TROUBLE
                or (row.unsolved and server.label in {"Jellyfin", "Emby"})
            )
        ]
        unfinished = [
            _name(server) for server, item in zip(servers, waits, strict=True) if item.unfinished
        ]
        # Also when JRiver is off now: nobody else knows which songs are missing.
        short = _Waits.of(mapping(waiting.get("jriver"))).short
        if short and "JRiver" not in rows_of:
            unfinished.append("JRiver")
        self._unfinished = bool(unfinished)
        note = notes.SERVERS_LIVE()
        if short:
            note += " " + words.JRIVER_SHORT(names=", ".join(short)) + "."
        if unclear:
            note += " " + words.SERVERS_UNCLEAR(names=", ".join(unclear))
        if never:
            note += " " + words.SERVERS_NOT_ASKED(names=", ".join(never))
        return self.ended(
            AuditOutcome(
                tuple(rows),
                # The saved record of the last check stays in English.
                waiting_summary(total, unclear, ", ".join(short or unfinished), never),
                note,
                total,
                read=len(servers),
                total=len(servers),
            ),
            unread={UNREACHABLE: len(silent), NEVER: len(never)},
            unsolved=len({*unclear, *unfinished} - {*silent, *never}),
        )

    def found_text(self, found: int) -> str:
        if not self._any:
            return words.SERVERS_NONE()
        if found:
            return words.SERVERS_FOUND(n=found)
        if self._unfinished:
            return words.SERVERS_UNFINISHED()
        if not self._asked:
            return words.SERVERS_NO_ANSWER_YET()
        clear = not self.unread and not self.unsolved
        return (words.SERVERS_NOTHING if clear else words.SERVERS_ANSWERED_NOTHING)()

    @staticmethod
    def _row(server: MediaServerHealth, waiting: _Waits, last: MediaServerHealth) -> ToolRow:
        count, name = waiting.count, _name(server)
        unread = _never(server) or _silent(server)
        if server.checked_at is None:
            answer = words.SERVERS_NO_ANSWER_YET()
        else:
            answer = f"{answer_words(server.label, server.state)} · {ago(server.checked_at)}"
        tooltip = ""
        refresh = ""
        if (
            server.label in {"Jellyfin", "Emby"}
            and last.checked_at
            and server.checked_at
            and last.state not in _ANSWERED
        ):
            probe = answer_words(server.label, server.state)
            if _silent(server) and server.state not in {"missing_credential", "credential_missing"}:
                probe = notes.SERVERS_CHECK_FAILED()
            answer = f"{probe} · {server.checked_at.astimezone():%H:%M:%S}"
            if last.state == "accepted":
                unread = False
            reply = answer_words(last.label, last.state)
            refresh = f"{reply} · {last.checked_at.astimezone():%x %H:%M:%S}"
            tooltip = (
                f"{answer} · {server.checked_at.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC\n"
                f"{refresh} · {last.checked_at.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC"
            )
        waits = {
            "Jellyfin": words.SERVERS_TOLD,
            "Emby": words.SERVERS_TOLD,
            "Lidarr": words.SERVERS_ONLY_CHECKED,
        }.get(server.label)
        here = {
            "Kodi": words.SERVERS_DO_KODI,
            "JRiver": words.JRIVER_PLACES,
            "Navidrome": words.SERVERS_DO_NAVIDROME,
            "Lidarr": words.SERVERS_DO_LIDARR,
        }.get(server.label, words.SERVERS_REFRESH)
        if count and server.label in {"Kodi", "JRiver"}:
            here = words.SERVERS_DO_SEND
        return ToolRow(
            name,
            (
                name,
                answer,
                (refresh or waits())
                if waits is not None
                else words.SERVERS_UNFINISHED()
                if waiting.unfinished
                else words.SERVERS_WAITING(n=count)
                if count
                else words.SERVERS_NO_WAITING(),
                here(),
            ),
            "",
            selectable=False,
            unread=unread,
            tooltip=tooltip,
            unsolved=not unread
            and (
                server.state in _TROUBLE
                or waiting.unfinished
                or _silent(server)
                or (refresh != "" and last.state not in _CLEAR)
            ),
        )

    # The Overview writes nothing: the page offers none of these.
    def preview(self, _service: Any, _rows: Sequence[ToolRow]) -> PreviewOutcome:
        return PreviewOutcome(None, 0, words.SERVERS_START())

    def apply(self, _service: Any, _preview: PreviewOutcome, _progress: Progress) -> ApplyOutcome:
        raise ValueError("The Overview changes nothing.")

    def undo(self, _service: Any, _operation_id: str) -> str:
        raise ValueError("The Overview changes nothing.")

    def undo_spec(self, _outcome: ApplyOutcome) -> WriteConfirmationSpec:
        raise ValueError("The Overview changes nothing.")

    def choose(self, _service: Any, _row: ToolRow, _value: str) -> str:
        return words.SERVERS_START()


__all__ = [
    "JRIVER_PLACES",
    "KODI_CLEAN",
    "KODI_COVERS",
    "KODI_PICTURES",
    "KODI_PLAYLISTS",
    "OUTSIDE",
    "OVERVIEW",
    "REFRESH",
    "SERVERS",
    "TASK",
    "KodiTask",
    "MediaServersHome",
    "ServerPlaces",
    "ServerTabs",
    "ServerTask",
    "answer_words",
    "device_of",
    "file_and_folder",
    "first_names",
    "kodi_devices",
]
