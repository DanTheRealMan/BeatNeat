"""The JRiver Media Center operations and their health (0.8.63, phase 1).

The shared automation service delegates here (HTTP, MCP and the CLI's ``automation call`` reach
the same methods):

* ``media_servers.jriver.test``: the connection's Test (certificate, version, log-in, a
  suggested mapping); read-only.
* ``media_servers.jriver.check``: the read-only Check, a long job (Pause, Continue and Cancel).
* ``media_servers.waiting``: what waits to be sent, per program (no network).
* ``media_servers.waiting.preview``: the exact lines, read from JRiver, and their confirmation.
* ``media_servers.waiting.send``: send a confirmed preview, a long job that pauses between
  entries (by itself when JRiver cuts it off); Continue picks up at the first unfinished
  entry.
* ``media_servers.follow_up.undo``: undo one sent follow-up, checking each entry first.
* ``media_servers.history_copy``: copy the ratings and plays now (read-only; a long job).

The follow-up after each write is queued by ``MediaServerOperations.refresh_receipts`` and, under
JRiver: Update mode = With each Apply, sent at once; otherwise it waits. A periodic retry (the API
server, hourly) sends what waits under With each Apply once JRiver answers again, and refreshes
the Home row either way.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy.orm import sessionmaker

from beatneat.application.jriver_follow_up import FollowUpRefused, JRiverFollowUp
from beatneat.application.jriver_library import JRiverLibrary
from beatneat.application.media_server_follow_up_recovery import discard_media_server_send
from beatneat.application.media_server_health import (
    read_media_server_health,
    save_media_server_health,
)
from beatneat.providers.media_server_http import MediaServerRequestError

if TYPE_CHECKING:
    from sqlalchemy import Connection

    from beatneat.config import UserSettings
    from beatneat.db.engine import SessionFactory

type Changes = tuple[Sequence[tuple[str, str]], Sequence[tuple[str, str]]]
TEST: Final = "media_servers.jriver.test"
CHECK: Final = "media_servers.jriver.check"
WAITING: Final = "media_servers.waiting"
WAITING_PREVIEW: Final = "media_servers.waiting.preview"
WAITING_SEND: Final = "media_servers.waiting.send"
UNDO: Final = "media_servers.follow_up.undo"
HISTORY_COPY: Final = "media_servers.history_copy"
_RESULT_STATES: Final = {
    "completed": "clear",
    "on_request": "waiting",
    "partial": "waiting",
    "paused": "waiting",
    "stopped": "waiting",
}


class JRiverOperations:
    """JRiver's operations over one database and the saved settings (see the module)."""

    def __init__(
        self,
        session_factory: SessionFactory,
        settings: Callable[[], UserSettings],
        *,
        health_data_directory: Path | None = None,
        follow_up: JRiverFollowUp | None = None,
    ) -> None:
        self._settings = settings
        self.follow_up = follow_up or JRiverFollowUp(session_factory, settings)
        self.library = JRiverLibrary(self.follow_up, session_factory)
        self._health_data_directory = health_data_directory
        self.follow_up.saving_state = self.saving_state

    def enabled(self) -> bool:
        return bool(self._settings().media_server_jriver.enabled)

    # ---- health ----------------------------------------------------------------------------
    def save_health(self, state: str, *, detail: str = "") -> None:
        if self._health_data_directory is None:
            return
        left = False
        try:
            document = self.follow_up.waiting()
            waiting, left = int(document.get("change_count") or 0), _left(document)
        except Exception:
            waiting = 0
        if state == "clear" and (waiting or left):
            state = "waiting"
        if state == "waiting":
            waiting = max(1, waiting)  # a playlist repair counts as one
        if state == "clear":
            # 0.8.64: a removed copy whose history could not be carried is a Needs you
            # notice (a warning), naming the files.
            missed = self.not_carried()
            if missed:
                state, detail = "history_not_carried", _names(missed)
        save_media_server_health(
            self._health_data_directory,
            self._settings(),
            {"jriver": {"status": state, "waiting": waiting, "detail": detail}},
        )

    def _saved_state(self) -> str:
        if self._health_data_directory is None:
            return ""
        saved = read_media_server_health(self._settings(), self._health_data_directory)
        return next((server.state for server in saved if server.label == "JRiver"), "")

    def save_left(self) -> None:
        """0.9.9: what Home shows after a change ended, failed or was cancelled (no network):
        "waiting" while something can go on or a playlist is short, and no longer than that. A
        problem that Home names stays."""

        saved = self._saved_state()
        if saved not in {"clear", "unknown", "waiting"}:
            return
        try:
            left = _left(self.follow_up.waiting())
        except Exception:
            return  # not known now: the hourly retry looks again
        if left or saved == "waiting":
            self.save_health("waiting" if left else "clear")

    @contextmanager
    def saving_state(self) -> Iterator[None]:
        """0.9.9: around a playlist repair or an Undo: Home says "waiting" before the first
        write, so it does too when BeatNeat is stopped in the middle."""

        if self._saved_state() == "clear":
            self.save_health("waiting")
        try:
            yield
        finally:
            self.save_left()

    def discard_send(
        self, connection: Connection, arguments: Mapping[str, Any], result: object
    ) -> dict[str, Any]:
        """0.9.9: a cancelled send or repair, in its run's transaction, and what is left."""

        receipt = discard_media_server_send(connection, arguments, result)
        JRiverOperations(
            sessionmaker(bind=connection),
            self._settings,
            health_data_directory=self._health_data_directory,
        ).save_left()
        return receipt

    # ---- after each write --------------------------------------------------------------------
    def follow_receipts(
        self, receipts: Mapping[str, Changes], *, automatic: bool
    ) -> dict[str, Any]:
        """Queue the receipts' JRiver lines; send them at once under With each Apply."""

        queued = self.follow_up.queue(receipts)
        if queued["status"] not in {"waiting", "no_changes", "already_waiting"}:
            return queued
        settings = self._settings()
        if not automatic or settings.jriver_update_mode != "with_apply":
            self.save_health("waiting" if queued["status"] == "waiting" else "clear")
            return {
                **queued,
                "message": "JRiver's changes wait: Send waiting changes in Settings previews "
                "and sends them."
                if queued["status"] == "waiting"
                else "Nothing for JRiver.",
            }
        sent = self.follow_up.send_waiting_automatically()
        self.save_health(_state_of(sent), detail=_version_of(sent))
        return {**queued, "sent": sent}

    # ---- the operations --------------------------------------------------------------------
    def test(self) -> dict[str, Any]:
        result = self.library.test_connection()
        state = {
            "ok": "clear",
            "not_answering": "not_answering",
            "version_not_tested": "version_not_tested",
            "too_old": "too_old",
            "credential_rejected": "credential_rejected",
            "certificate_changed": "certificate_changed",
        }.get(str(result.get("status")))
        if state == "clear" and self._saved_state() == "tag_settings":
            state = "tag_settings"  # only the Check looks at them
        if state is not None:
            self.save_health(state, detail=_version_of(result))
        return result

    def check(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        result = self.library.check(is_cancelled=is_cancelled, progress=progress)
        status = str(result.get("status"))
        if status in {"clear", "warning", "not_answering"}:
            saved = (result.get("tag_writing") or {}).get("fields_saved_in_tags")
            version = (result.get("version") or {}).get("state")
            self.save_health(
                "not_answering"
                if status == "not_answering"
                else "version_not_tested"
                if version == "untested"
                else "too_old"
                if version == "too_old"
                else "tag_settings"
                if saved
                else "clear",
                detail=_version_of(result),
            )
        return result

    def not_carried(self) -> list[str]:
        try:
            return self.follow_up.not_carried()
        except Exception:
            return []  # the notice never stands in the way of a follow-up

    def waiting(self) -> dict[str, Any]:
        return {"servers": {"jriver": self.follow_up.waiting()}}

    def preview_waiting(
        self, follow_up_ids: Sequence[str] | None = None, *, confirmation_id: str | None = None
    ) -> dict[str, Any]:
        try:
            result = self.follow_up.preview(follow_up_ids, confirmation_id=confirmation_id)
        except MediaServerRequestError as error:
            self.save_health("not_answering")
            return {"status": "not_answering", "message": str(error), "lines": []}
        except FollowUpRefused as refusal:
            return {"status": "not_configured", "message": str(refusal), "lines": []}
        return result

    def send_waiting(
        self,
        confirmation_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        continuing: bool = False,
    ) -> dict[str, Any]:
        result = self.follow_up.send(
            confirmation_id, is_cancelled=is_cancelled, progress=progress, continuing=continuing
        )
        self.save_health(_state_of(result), detail=_version_of(result))
        return _with_not_carried(result, self.not_carried())

    def undo(self, follow_up_id: str) -> dict[str, Any]:
        with self.saving_state():
            result = self.follow_up.undo(follow_up_id)
            self.save_health("clear")
        return result

    def copy_history(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        checkpoint: Mapping[str, Any] | None = None,
        save_checkpoint: Callable[[Mapping[str, Any]], None] | None = None,
        restart_count: int = 0,
    ) -> dict[str, Any]:
        del restart_count
        return self.library.copy_history(
            is_cancelled=is_cancelled,
            progress=progress,
            checkpoint=checkpoint,
            save_checkpoint=save_checkpoint,
        )

    def retry_tick(self) -> dict[str, Any]:
        """The periodic retry: send what waits under With each Apply, else refresh the row."""

        if not self.enabled():
            return {"status": "disabled"}
        waiting = self.follow_up.waiting()
        if not _left(waiting):
            self.save_left()
            return {"status": "clear"}
        if waiting["items"] and self._settings().jriver_update_mode == "with_apply":
            result = self.follow_up.send_waiting_automatically()
            self.save_health(_state_of(result), detail=_version_of(result))
            return result
        try:
            self.follow_up.client().alive()
        except (MediaServerRequestError, FollowUpRefused):
            self.save_health("not_answering")
            return {"status": "not_answering"}
        self.save_health("waiting")
        return {"status": "waiting"}


def _left(waiting: Mapping[str, Any]) -> bool:
    """0.9.9: whether something waits or can go on, or a playlist misses songs that BeatNeat
    didn't put back."""

    return bool(waiting.get("items") or waiting.get("unfinished_playlists"))


def _state_of(result: Mapping[str, Any]) -> str:
    status = str(result.get("status"))
    if status == "waiting":
        reason = str(result.get("reason") or "")
        if reason.startswith("certificate"):
            return "certificate_changed"
        if reason in {"version_not_tested", "credential_rejected"}:
            return reason
        if reason == "no_flag":
            return "too_old"
        return "not_answering"
    if status == "not_configured":
        return "not_configured"
    return _RESULT_STATES.get(status, "clear")


def _names(paths: Sequence[str]) -> str:
    """The first file's name and how many more: a Home row's short detail."""

    first = PurePath(paths[0].replace("\\", "/")).name[:40]
    return first if len(paths) == 1 else f"{first} and {len(paths) - 1:,} more"


def _with_not_carried(result: dict[str, Any], missed: Sequence[str]) -> dict[str, Any]:
    """0.8.64: a send says which removed copies' history could not be carried (a warning)."""

    if not missed:
        return result
    warnings = list(result.get("warnings") or ())
    warnings.append(
        f"JRiver history could not be carried to the kept copy for {len(missed):,} removed "
        f"{'copy' if len(missed) == 1 else 'copies'}: {', '.join(missed[:10])}"
        + (" and more." if len(missed) > 10 else ".")
    )
    return {**result, "not_carried": list(missed), "warnings": warnings}


def _version_of(result: Mapping[str, Any]) -> str:
    version = result.get("version")
    if isinstance(version, Mapping):
        text = version.get("version")
        if isinstance(text, str):
            return text[:32]
    return ""


def _programs_enabled(settings: UserSettings) -> bool:
    return settings.media_server_jriver.enabled or any(
        device.enabled for device in settings.media_server_kodi
    )


HISTORY_STATE_FILE: Final = "media-server-history-copy-state.json"
RETRY_STATE_FILE: Final = "media-server-retry-state.json"


def history_copy_schedule(settings: UserSettings) -> Any:
    """The copy of ratings and plays (answer C2): daily at 03:00, Sundays at 03:00, or off;
    off as well while neither JRiver nor a Kodi device is enabled."""

    from beatneat.application.manifest_schedule import ScheduleSettings

    value = settings.media_server_history_copy
    if value == "off" or not _programs_enabled(settings):
        return ScheduleSettings(schedule="off")
    return ScheduleSettings(schedule=value, day="sunday", time="03:00")


def retry_schedule(settings: UserSettings) -> Any:
    """The periodic retry of waiting changes: hourly while JRiver or a Kodi device is
    enabled."""

    from beatneat.application.manifest_schedule import ScheduleSettings

    if not _programs_enabled(settings):
        return ScheduleSettings(schedule="off")
    return ScheduleSettings(schedule="hourly", time="00:17", missed="after_start")


def start_monitors(service: Any, report: Callable[[str], None] | None) -> tuple[Any, ...]:
    """The API server's media server monitors: the scheduled history copy (JRiver and Kodi),
    submitted as an operation run (Pause, Continue and Cancel; never twice at once), the hourly
    retry, and Navidrome's scans after writes (``automation/navidrome_operations``)."""

    from beatneat.application.manifest_schedule import (
        ManifestCheckMonitor,
        ManifestCheckStateStore,
    )

    def submit_copy(moment: Any) -> str | None:
        if not service._writes_accepted_for_runs():
            return None
        runs = service.operation_runs
        if int(runs.list_runs(status="active", operation=HISTORY_COPY, limit=1).get("total") or 0):
            return None
        document = runs.submit(
            HISTORY_COPY, {"scheduled_for": moment.isoformat()}, transport="schedule"
        )
        run_id = document.get("run_id")
        return run_id if isinstance(run_id, str) and run_id else None

    def retry(_moment: Any) -> str | None:
        if not service._writes_accepted_for_runs():
            return None
        result = service.media_server_operations.programs.retry_tick()
        statuses = sorted({str(item.get("status") or "checked") for item in result.values()})
        return ",".join(statuses) or "checked"

    data = service.paths.data_dir
    history = ManifestCheckMonitor(
        read_settings=lambda: history_copy_schedule(service._settings()),
        store=ManifestCheckStateStore(data / HISTORY_STATE_FILE),
        submit=submit_copy,
        label="copy of ratings and plays",
        thread_name="mp3-cleaner-media-history",
        paused=service._update_checks_paused,
        report=report,
        first_delay_seconds=max(60.0, service.update_check_start_delay_seconds),
    )
    retrying = ManifestCheckMonitor(
        read_settings=lambda: retry_schedule(service._settings()),
        store=ManifestCheckStateStore(data / RETRY_STATE_FILE),
        submit=retry,
        label="media server retry",
        thread_name="mp3-cleaner-media-retry",
        paused=service._update_checks_paused,
        report=None,
        first_delay_seconds=max(60.0, service.update_check_start_delay_seconds),
    )
    history.start()
    retrying.start()
    navidrome = service.media_server_operations.navidrome
    if navidrome is not None:
        navidrome.start()
        return history, retrying, navidrome
    return history, retrying
