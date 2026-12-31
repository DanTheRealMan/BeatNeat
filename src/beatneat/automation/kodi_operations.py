"""Kodi's operations and their health (0.8.63, phase 1).

The shared automation service delegates here (HTTP, MCP and the CLI's ``automation call`` reach
the same methods). Kodi's own operations:

* ``media_servers.kodi.test``: one device's Test (certificate, version, the web-server user, a
  suggested mapping); read-only.
* ``media_servers.kodi.check``: the read-only Check, a long job.
* ``media_servers.kodi.clean.preview`` and ``media_servers.kodi.clean``: Kodi's Clean on request,
  with the exact songs it would remove; refused while a mapped folder isn't reachable here,
  or it or a Kodi music source looks missing from this computer (0.8.64: Kodi 22 lists no
  folder, so what this computer sees decides). 0.9.9: a folder below one with no song on disk is
  named, and the Clean needs the names of these folders as ``deleted_folders``.
* ``media_servers.kodi.covers.preview`` and ``media_servers.kodi.covers.refresh``: drop one
  folder's cached covers on every enabled device, with a preview of what is removed.

The waiting changes, their preview, send and Undo and the history copy are shared with JRiver
(``automation/media_server_programs``). The follow-up after each write is queued by
``MediaServerOperations.refresh_receipts`` and, under Kodi: Update mode = With each Apply, sent
at once; the hourly retry sends what waits once Kodi answers again.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.jriver_follow_up import FollowUpRefused
from beatneat.application.kodi_follow_up import KodiFollowUp, kodi_enabled
from beatneat.application.kodi_library import KodiLibrary
from beatneat.application.media_server_health import (
    read_media_server_health,
    save_media_server_health,
)
from beatneat.providers.media_server_http import MediaServerRequestError

if TYPE_CHECKING:
    from beatneat.config import UserSettings
    from beatneat.db.engine import SessionFactory

type Receipts = Mapping[str, tuple[Sequence[tuple[str, str]], Sequence[tuple[str, str]], bool]]
type Progress = Callable[[int, int, str], None]
TEST: Final = "media_servers.kodi.test"
CHECK: Final = "media_servers.kodi.check"
CLEAN_PREVIEW: Final = "media_servers.kodi.clean.preview"
CLEAN: Final = "media_servers.kodi.clean"
COVERS_PREVIEW: Final = "media_servers.kodi.covers.preview"
COVERS: Final = "media_servers.kodi.covers.refresh"
_RESULT_STATES: Final = {
    "completed": "clear",
    "partial": "waiting",
    "stopped": "waiting",
    "on_request": "waiting",
}


class KodiOperations:
    """Kodi's operations over one database and the saved settings (see the module)."""

    def __init__(
        self,
        session_factory: SessionFactory,
        settings: Callable[[], UserSettings],
        *,
        health_data_directory: Path | None = None,
        follow_up: KodiFollowUp | None = None,
    ) -> None:
        self._settings = settings
        self.follow_up = follow_up or KodiFollowUp(session_factory, settings)
        self.library = KodiLibrary(self.follow_up, session_factory, settings)
        self._health_data_directory = health_data_directory

    def enabled(self) -> bool:
        return kodi_enabled(self._settings())

    # ---- health ----------------------------------------------------------------------------
    def save_health(self, state: str, *, detail: str = "", device: str | None = None) -> None:
        """Save the state of the last job. 0.9.9: and what each device that was asked in it
        answered, so that one doesn't speak for another. ``device``: ``state`` is its own (None:
        nobody's; the first device without a name is "")."""

        said = {"": "clear", "not_configured": "not_configured"}
        answers = {
            url: (said.get(reason) or _state_of({"status": "waiting", "reason": reason}), text)
            for url, (reason, text) in self.follow_up.take_answers().items()
        }
        if self._health_data_directory is None:
            return
        if device is not None:
            with suppress(FollowUpRefused):
                answers[self.follow_up.device(device).connection.url] = (state, detail)
        try:
            waiting = int(self.follow_up.waiting().get("change_count") or 0)
        except Exception:
            waiting = 0
        if state == "clear" and waiting:
            state = "waiting"
        save_media_server_health(
            self._health_data_directory,
            self._settings(),
            {
                "kodi": {
                    "status": state,
                    "waiting": waiting,
                    "detail": detail,
                    "answers": answers,
                }
            },
        )

    def _saved_state(self, device: str) -> str:
        """The last answer of this device ("": the first)."""

        if self._health_data_directory is None:
            return ""
        saved = read_media_server_health(
            self._settings(), self._health_data_directory, each_device=True
        )
        return next(
            (
                server.state
                for server in saved
                if server.label == "Kodi"
                and (not device or server.device.casefold() in {"", device.strip().casefold()})
            ),
            "",
        )

    # ---- after each write --------------------------------------------------------------------
    def follow_receipts(self, receipts: Receipts, *, automatic: bool) -> dict[str, Any]:
        """Queue the receipts' Kodi lines; send them at once under With each Apply."""

        queued = self.follow_up.queue(receipts)
        if queued["status"] not in {"waiting", "no_changes", "already_waiting"}:
            return queued
        settings = self._settings()
        if not automatic or settings.kodi_update_mode != "with_apply":
            self.save_health("waiting" if queued["status"] == "waiting" else "clear")
            return {
                **queued,
                "message": "Kodi's changes wait: Send waiting changes in Settings previews and "
                "sends them."
                if queued["status"] == "waiting"
                else "Nothing for Kodi.",
            }
        sent = self.follow_up.send_waiting_automatically()
        self.save_health(_state_of(sent), detail=_version_of(sent))
        return {**queued, "sent": sent}

    # ---- Kodi's own operations ---------------------------------------------------------------
    def test(self, device: str | None = None) -> dict[str, Any]:
        result = self.library.test_connection(device)
        state = {
            "ok": "clear",
            "not_answering": "not_answering",
            "version_not_tested": "version_not_tested",
            "too_old": "too_old",
            "credential_rejected": "credential_rejected",
            "certificate_changed": "certificate_changed",
        }.get(str(result.get("status")))
        if state == "clear" and self._saved_state(device or "") == "startup_scan":
            state = "startup_scan"  # only the Check looks at it
        if state is not None:
            self.save_health(state, detail=_version_of(result), device=device or "")
        return result

    def check(
        self,
        device: str | None = None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        result = self.library.check(device, is_cancelled=is_cancelled, progress=progress)
        status = str(result.get("status"))
        if status in {"clear", "warning", "not_answering"}:
            version = (result.get("version") or {}).get("state")
            startup = (result.get("settings") or {}).get("update_library_on_startup")
            self.save_health(
                "not_answering"
                if status == "not_answering"
                else "version_not_tested"
                if version == "untested"
                else "too_old"
                if version == "too_old"
                else "startup_scan"
                if startup
                else "shared_library"
                if result.get("shared_library")
                else "clear",
                detail=_version_of(result),
                device=device or "",
            )
        return result

    def preview_clean(
        self,
        device: str | None = None,
        *,
        every_song: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        return self.library.preview_clean(
            device, every_song=every_song, is_cancelled=is_cancelled, progress=progress
        )

    def clean(
        self,
        confirmation_id: str,
        *,
        deleted_folders: Sequence[str] = (),
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        return self.library.clean(
            confirmation_id,
            deleted_folders=deleted_folders,
            is_cancelled=is_cancelled,
            progress=progress,
        )

    def preview_covers(
        self,
        folder: str,
        device: str | None = None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        return self.library.preview_covers(
            folder, device, is_cancelled=is_cancelled, progress=progress
        )

    def refresh_covers(
        self,
        confirmation_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        return self.library.refresh_covers(
            confirmation_id, is_cancelled=is_cancelled, progress=progress
        )

    # ---- the shared follow-up operations (automation/media_server_programs) --------------------
    def preview_waiting(
        self, follow_up_ids: Sequence[str] | None = None, *, confirmation_id: str | None = None
    ) -> dict[str, Any]:
        try:
            return self.follow_up.preview(follow_up_ids, confirmation_id=confirmation_id)
        except MediaServerRequestError as error:
            self.save_health("not_answering")
            return {"server": "kodi", "status": "not_answering", "message": str(error), "lines": []}
        except FollowUpRefused as refusal:
            return {
                "server": "kodi",
                "status": "not_configured",
                "message": str(refusal),
                "lines": [],
            }

    def send_waiting(
        self,
        confirmation_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
        continuing: bool = False,
    ) -> dict[str, Any]:
        result = self.follow_up.send(
            confirmation_id, is_cancelled=is_cancelled, progress=progress, continuing=continuing
        )
        self.save_health(_state_of(result), detail=_version_of(result))
        return result

    def undo(self, follow_up_id: str) -> dict[str, Any]:
        result = self.follow_up.undo(follow_up_id)
        self.save_health("clear")
        return result

    def copy_history(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
        checkpoint: Mapping[str, Any] | None = None,
        save_checkpoint: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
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
        if not waiting["items"]:
            return {"status": "clear"}
        if self._settings().kodi_update_mode == "with_apply":
            result = self.follow_up.send_waiting_automatically()
            self.save_health(_state_of(result), detail=_version_of(result))
            return result
        state = "waiting"
        for view in self.follow_up.enabled_devices():  # each of them: one says nothing of another
            try:
                self.follow_up.connect(view)
            except (MediaServerRequestError, FollowUpRefused):
                state = "not_answering"
        self.save_health(state)
        return {"status": state}


def _state_of(result: Mapping[str, Any]) -> str:
    status = str(result.get("status"))
    if status == "waiting":
        reason = str(result.get("reason") or "")
        if reason.startswith("certificate"):
            return "certificate_changed"
        if reason in {"version_not_tested", "credential_rejected", "too_old"}:
            return reason
        return "not_answering"
    if status == "not_configured":
        return "not_configured"
    if status == "refused":
        return "waiting"
    return _RESULT_STATES.get(status, "clear")


def _version_of(result: Mapping[str, Any]) -> str:
    version = result.get("version")
    if isinstance(version, Mapping):
        text = version.get("version") or version.get("interface")
        if isinstance(text, str):
            return text[:32]
    return ""


__all__ = [
    "CHECK",
    "CLEAN",
    "CLEAN_PREVIEW",
    "COVERS",
    "COVERS_PREVIEW",
    "TEST",
    "KodiOperations",
]
