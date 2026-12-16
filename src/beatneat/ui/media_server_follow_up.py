"""Schedule media server follow-up for writes completed by desktop controllers."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Slot

from beatneat.automation.media_server_operations import MediaServerOperations
from beatneat.ui.service_task import TaskRunner

if TYPE_CHECKING:
    from beatneat.db.engine import SessionFactory

_SERVER_NAMES = {"jellyfin": "Jellyfin", "emby": "Emby", "navidrome": "Navidrome"}
_ISSUES = {
    "failed": "the request failed",
    "unavailable": "the follow-up is unavailable",
    "partial": "only some notifications were received",
    "deferred": "a scan is already running",
    "credential_missing": "store a credential in Settings",
    "not_configured": "complete the connection in Settings",
}


def report_media_server_follow_up(report: object, announce: Callable[[str, str], object]) -> None:
    if not isinstance(report, Mapping):
        return
    if report.get("status") == "unavailable":
        announce("Media server refresh unavailable", "The verified media write completed.")
        return
    servers = report.get("servers")
    if not isinstance(servers, Mapping):
        return
    lidarr = servers.get("lidarr")
    if isinstance(lidarr, Mapping) and lidarr.get("status") == "warning":
        announce(
            "Lidarr can retag shared files",
            "Open Settings > Plex and media servers > Other media servers.",
        )
    issues: list[str] = []
    for server, name in _SERVER_NAMES.items():
        outcome = servers.get(server)
        status = outcome.get("status") if isinstance(outcome, Mapping) else None
        if isinstance(status, str) and (message := _ISSUES.get(status)) is not None:
            issues.append(f"{name} · {message}")
    # 0.8.63 (T1002): JRiver or Kodi failing after the write (it did not answer, or its
    # follow-up raised) is said too; the write itself is done.
    for server, name in (("jriver", "JRiver"), ("kodi", "Kodi")):
        outcome = servers.get(server)
        status = outcome.get("status") if isinstance(outcome, Mapping) else None
        if status in {"unavailable", "not_answering", "failed"}:
            issues.append(f"{name} · it did not answer; its changes wait for the next try")
    # 0.8.63: JRiver's changes sent with an Apply that stopped or could not go yet wait.
    jriver = servers.get("jriver")
    sent = jriver.get("sent") if isinstance(jriver, Mapping) else None
    if isinstance(sent, Mapping) and sent.get("status") in {"paused", "waiting", "partial"}:
        issues.append("JRiver · its changes wait; Home shows how many")
    # 0.8.63: the same for Kodi.
    kodi = servers.get("kodi")
    sent = kodi.get("sent") if isinstance(kodi, Mapping) else None
    if isinstance(sent, Mapping) and sent.get("status") in {"stopped", "waiting", "partial"}:
        issues.append("Kodi · its changes wait; Home shows how many")
    if issues:
        announce("Media server refresh needs attention", ". ".join(issues) + ".")


class DesktopMediaServerFollowUp(QObject):
    def __init__(
        self,
        parent: QObject,
        session_factory: SessionFactory,
        announce: Callable[[str, str], object],
        reported: Callable[[], object] | None = None,
    ) -> None:
        super().__init__(parent)
        self._announce = announce
        # 0.8.63 (T1002): after each follow-up, Needs you reads the programs' health
        # again, on every page (Home's own reads stop while it is hidden).
        self._reported = reported
        self._operations = MediaServerOperations.for_session(session_factory)
        self._pending: dict[str, None] = {}
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._completed)
        self._runner.failed.connect(self._failed)

    def enqueue(self, receipt_ids: Sequence[str]) -> None:
        self._pending.update(dict.fromkeys(receipt_ids))
        self._start()

    def _start(self) -> None:
        if self._runner.busy or not self._pending:
            return
        ids = tuple(self._pending)
        self._pending.clear()
        operations = self._operations

        def refresh(_progress: object) -> object:
            if not operations.enabled():
                return None
            return operations.refresh_receipts(ids, automatic=True)

        self._runner.start("refresh", refresh)

    @Slot(str, object)
    def _completed(self, _phase: str, result: object) -> None:
        report_media_server_follow_up(result, self._announce)
        if self._reported is not None and result is not None:
            self._reported()
        self._start()

    @Slot(str, str)
    def _failed(self, _phase: str, _message: str) -> None:
        self._completed(_phase, {"status": "unavailable"})

    def shutdown(self) -> None:
        self._pending.clear()
        self._runner.discard()
