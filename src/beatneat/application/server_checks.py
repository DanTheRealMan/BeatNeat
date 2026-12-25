"""The saved checks of Tools > Media servers (0.9.9): one tool, and one last check for each task.

Tools saves the last check of a tool (``ui-tool-audits-v1``). Each task of Media servers has a key
of its own there, so one check no longer overwrites another's. ``task_checks`` reads them back:

* Versions before 0.9.9 saved the refresh under ``media_servers``, and both Kodi tasks under
  ``kodi_library``. Such a check still counts for its own task until that task is checked again.
* A check is out of date once the job it leads to was started (``operation_runs``), in this window
  or on the server: after a Clean its songs are no longer waiting. It is left out then. Finished
  jobs are deleted after a while (``operation_run_retention_days``). A check older than that is
  left out too: nobody can tell any more whether it was used.

Tools has one row for the tool: ``fold_server_checks`` adds the tasks' results up and names each.
All is well there only when every task was checked for every server that is on. What wasn't is
counted (``unread``) and named. Which servers a check was for is saved beside it
(``save_check_servers``), by their addresses: a new server, or one with another address, was not
checked yet. A check without that note (saved before 0.9.9) proves nothing for any server.
**Cached pictures** is checked for one folder, so it never speaks for the Library: it counts with
what it found, and is never missed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING, Final

from sqlalchemy import bindparam, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.media_server_health import EnabledServer, enabled_servers
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository

if TYPE_CHECKING:
    from beatneat.config import UserSettings

TOOL: Final = "media_servers"
REFRESH_CHECK: Final = "media_servers_refresh"
# Refresh servers for one write or one folder: it never answers for the other writes.
REFRESH_PART_CHECK: Final = "media_servers_refresh_part"
PICTURES_CHECK: Final = "kodi_pictures"
CLEAN_CHECK: Final = "kodi_clean"
_KODI_LIBRARY: Final = "kodi_library"  # both of Kodi library's tasks, before 0.9.9

_CHECK_SERVERS_KEY: Final = "media-server-check-servers-v1"
_FOR_ONE_KODI: Final = frozenset({"kodi_album_covers", "kodi_playlists", CLEAN_CHECK})

NOTHING_SET_UP: Final = "No media server is set up"
_NOTHING_WAITING: Final = "Nothing waiting"
# The Overview's lines, saved here or worded by the page ("Nothing waits for your servers").
_WAITING: Final = re.compile(
    r"(?:Nothing|[\d,]+ changes?) wait|A change isn't finished|No answer saved yet"
)


@dataclass(frozen=True, slots=True)
class _Task:
    """A task's check: its key, its name in saved text, and the jobs that use the check up."""

    key: str
    name: str
    jobs: tuple[str, ...] = ()


# In the order of the tabs.
_TASKS: Final = (
    _Task(TOOL, "Waiting"),
    _Task(REFRESH_CHECK, "Refresh", ("media_servers.refresh",)),
    _Task(
        "kodi_album_covers",
        "Kodi album covers",
        (
            "media_servers.kodi.album_covers.group.execute",
            "media_servers.kodi.album_covers.group.undo.execute",
        ),
    ),
    _Task(
        "kodi_playlists",
        "Kodi playlists",
        ("media_servers.kodi.playlists.repair.execute", "library.playlists.catch_up.undo"),
    ),
    _Task(PICTURES_CHECK, "Kodi cached pictures", ("media_servers.kodi.covers.refresh",)),
    _Task(CLEAN_CHECK, "Kodi clean", ("media_servers.kodi.clean",)),
    _Task(
        "jriver_playlists",
        "JRiver playlists",
        (
            "media_servers.jriver.playlists.repair.execute",
            "media_servers.jriver.playlists.repair.undo",
        ),
    ),
)
_KEYS: Final = frozenset({_KODI_LIBRARY, REFRESH_PART_CHECK, *(task.key for task in _TASKS)})
_LAST_JOBS: Final = text(
    "SELECT operation, max(submitted_at) FROM operation_runs "
    "WHERE operation IN :operations GROUP BY operation"
).bindparams(bindparam("operations", expanding=True))


def waiting_summary(
    count: int, unclear: Sequence[str] = (), unfinished: str = "", never: Sequence[str] = ()
) -> str:
    """The Overview's saved line. It tells the Overview's checks from an older refresh. ``unclear``:
    the servers whose last answer was a problem, or that did not answer. ``unfinished``: where a
    change stopped halfway. ``never``: the servers that nobody has asked yet."""

    said = (
        f"{count:,} {'change' if count == 1 else 'changes'} waiting"
        if count or unfinished
        else _NOTHING_WAITING
    )
    if unfinished:
        said += f", a change isn't finished ({unfinished})"
    if unclear:
        said += f", no clear answer from {', '.join(unclear)}"
    return f"{said}, {', '.join(never)} never checked" if never else said


def _servers_of(settings: UserSettings) -> dict[str, tuple[EnabledServer, ...]]:
    """The servers that each task has to be checked for, by its key."""

    servers = enabled_servers(settings)
    kodi = tuple(server for server in servers if server.kind == "kodi")
    with_playlists = {device.url for device in settings.media_server_kodi if device.playlist_folder}
    return {
        TOOL: servers,
        REFRESH_CHECK: servers,
        "kodi_album_covers": kodi,
        "kodi_playlists": tuple(server for server in kodi if server.url in with_playlists),
        CLEAN_CHECK: kodi,
        "jriver_playlists": tuple(server for server in servers if server.kind == "jriver"),
    }


def _check_servers(session: Session) -> dict[str, tuple[str, frozenset[str]]]:
    """For each task's saved check: its time, and the servers it was for."""

    model = session.scalar(select(AppSettingModel).where(AppSettingModel.key == _CHECK_SERVERS_KEY))
    try:
        document = json.loads(model.value) if model is not None else {}
        return {
            str(key): (str(value["at"]), frozenset(map(str, value["servers"])))
            for key, value in document.items()
        }
    except (AttributeError, KeyError, TypeError, ValueError):
        return {}


def servers_on(session: Session) -> frozenset[str]:
    """The keys of the servers that are on now."""

    return frozenset(
        server.key for server in enabled_servers(UserSettingsRepository(session).load())
    )


def save_check_servers(
    session: Session,
    task: str,
    since: datetime,
    device: str | None = None,
    *,
    among: Collection[str] | None = None,
) -> None:
    """Note which servers the check of ``task`` was for that was saved after ``since``: those of
    the task that are on, or of a Kodi task the ``device``. ``among``: the ones that were on when it
    began (``servers_on``); another address since then wasn't checked. Nothing when none was saved
    (the caller commits)."""

    record = ToolAuditRepository(session).load_all().get(task)
    servers = _servers_of(UserSettingsRepository(session).load()).get(task, ())
    if record is None or record.at < since or not servers:
        return
    keys = [server.key for server in servers]
    if task in _FOR_ONE_KODI and (device or len(keys) > 1):
        # Two devices of one name: the first is asked. Without a name nobody knows which it was.
        name = (device or "").casefold()
        keys = [server.key for server in servers if name and server.name.casefold() == name][:1]
    saved = {
        key: {"at": at, "servers": sorted(ids)}
        for key, (at, ids) in _check_servers(session).items()
        if key in _KEYS
    }
    keys = [key for key in keys if among is None or key in among]
    saved[task] = {"at": record.at.astimezone(UTC).isoformat(), "servers": keys}
    model = session.scalar(select(AppSettingModel).where(AppSettingModel.key == _CHECK_SERVERS_KEY))
    if model is None:
        model = AppSettingModel(key=_CHECK_SERVERS_KEY)
        session.add(model)
    model.value = json.dumps(saved, separators=(",", ":"), sort_keys=True)
    model.updated_at = datetime.now(UTC)


def _own(audits: Mapping[str, ToolAuditRecord]) -> dict[str, ToolAuditRecord]:
    """Every task's check under its own key, also one an older version saved."""

    own = {key: record for key, record in audits.items() if key in _KEYS}
    shared = own.get(TOOL)
    if shared is not None and not (
        shared.summary == NOTHING_SET_UP or _WAITING.match(shared.summary)
    ):
        own.setdefault(REFRESH_CHECK, own.pop(TOOL))
    if (kodi := own.pop(_KODI_LIBRARY, None)) is not None:
        pictures = "cached" in kodi.summary or "picture" in kodi.summary
        own.setdefault(PICTURES_CHECK if pictures else CLEAN_CHECK, kodi)
    return own


def task_checks(
    session: Session, audits: Mapping[str, ToolAuditRecord]
) -> dict[str, ToolAuditRecord]:
    """Each task's last check that still counts, by its key."""

    own = _own(audits)
    jobs = {job: task.key for task in _TASKS if task.key in own for job in task.jobs}
    if not jobs:
        return own
    kept_days = UserSettingsRepository(session).load().operation_run_retention_days
    if kept_days is not None:
        since = datetime.now(UTC) - timedelta(days=kept_days)
        for key in set(jobs.values()):
            if own[key].at < since:
                del own[key]
    for operation, submitted in session.execute(_LAST_JOBS, {"operations": list(jobs)}):
        started = datetime.fromisoformat(str(submitted))
        started = started if started.tzinfo is not None else started.replace(tzinfo=UTC)
        record = own.get(jobs[operation])
        if record is not None and started >= record.at:
            del own[jobs[operation]]
    return own


def read_task_checks(session_factory: sessionmaker[Session]) -> dict[str, ToolAuditRecord]:
    """``task_checks`` for a page that opens a task; none when they can't be read."""

    try:
        with session_factory() as session:
            return task_checks(session, ToolAuditRepository(session).load_all())
    except SQLAlchemyError:
        return {}


def fold_server_checks(
    session: Session, audits: Mapping[str, ToolAuditRecord]
) -> dict[str, ToolAuditRecord]:
    """``audits`` with one record for Media servers: what its tasks found together, each by name,
    and which tasks weren't checked for every server. It is as old as the oldest check it speaks
    of."""

    folded = {key: record for key, record in audits.items() if key not in _KEYS}
    if len(folded) == len(audits):
        return folded
    checks = task_checks(session, audits)
    if not checks:
        return folded
    said = [(task.name, checks[task.key]) for task in _TASKS if task.key in checks]
    said = [(name, check) for name, check in said if not check.clear] or said
    wanted, missing, names = _servers_of(UserSettingsRepository(session).load()), 0, []
    checked = _check_servers(session)
    for task in _TASKS:
        servers = wanted.get(task.key, ())
        at, keys = checked.get(task.key, ("", frozenset()))
        check = checks.get(task.key)
        if check is None or check.at.astimezone(UTC).isoformat() != at:
            keys = frozenset()
        if others := [server.name for server in servers if server.key not in keys]:
            missing += len(others)
            whole = len(others) == len(servers)
            names.append(task.name if whole else f"{task.name} on {', '.join(others)}")
    summary = " \u00b7 ".join(f"{name}: {check.summary}" for name, check in said)
    oldest = min(check.at for _name, check in said)
    held = min(max(check.at, check.holds or check.at) for _name, check in said)
    folded[TOOL] = ToolAuditRecord(
        oldest,
        sum(check.found for _name, check in said),
        f"{summary} \u00b7 Not checked: {', '.join(names)}" if names else summary,
        sha256("".join(check.revision for _name, check in said).encode()).hexdigest()[:32],
        unread=missing + sum(check.unread for check in checks.values()),
        unsolved=sum(check.unsolved for check in checks.values()),
        # A result that an earlier version saved can come from a part: it is never all well.
        whole=all(check.whole for key, check in checks.items() if key != PICTURES_CHECK),
        holds=held if held > oldest else None,
    )
    return folded


__all__ = [
    "CLEAN_CHECK",
    "NOTHING_SET_UP",
    "PICTURES_CHECK",
    "REFRESH_CHECK",
    "REFRESH_PART_CHECK",
    "fold_server_checks",
    "read_task_checks",
    "save_check_servers",
    "servers_on",
    "task_checks",
    "waiting_summary",
]
