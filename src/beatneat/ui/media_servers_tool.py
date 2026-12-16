"""Review verified write receipts before asking configured media servers to refresh."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from beatneat.automation.media_server_operations import MAX_REFRESH_RECEIPTS
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import plural
from beatneat.ui.tool_run import ApplyOutcome, AuditOutcome, PreviewOutcome, ToolFilter, ToolRow
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_RECEIPT_ID = re.compile(r"[0-9a-f]{32}")
_PREVIEW = "media_servers.refresh.preview"
_RESULT_TEXT = {
    "accepted": "Accepted the refresh request",
    "clear": "Tag writing is off for shared folders",
    "deferred": "A refresh is already running",
    "not_configured": "Needs connection settings",
    "unmapped": "No mapped changes",
    "credential_missing": "Needs a credential in Settings",
    "partial": "Accepted some requests",
    "failed": "Could not finish the request",
    "ok": "Tag-writing settings checked",
    "warning": "Check tag-writing settings",
    "unknown": "Could not confirm the result",
    "unavailable": "No reply",
    # 0.8.63: JRiver's changes join the waiting list; Send waiting changes previews them.
    "waiting": "Waiting: Send waiting changes in Settings shows the exact preview",
    "already_waiting": "Already waiting to be sent",
    "refused": "No request sent. Check the selected changes and folder mappings.",
    "disabled": "Off in Settings",
}
_SERVER_NAMES = {"jriver": "JRiver", "kodi": "Kodi"}


def _waits_for_exact_preview(name: str) -> bool:
    """0.8.63: JRiver's and each Kodi device's changes wait for their exact preview."""

    return name == "JRiver" or name == "Kodi" or name.startswith("Kodi (")


@dataclass(frozen=True, slots=True)
class _RefreshPlan:
    receipts: tuple[str, ...]
    targets: tuple[tuple[str, int, int], ...]
    changes: int
    mapped: int
    folders: int
    folder: str | None

    @classmethod
    def from_result(cls, result: Mapping[str, Any], folder: str | None) -> _RefreshPlan:
        return cls(
            tuple(result["operation_ids"]),
            tuple(
                (name, target["request_count"], target["mapped_change_count"])
                for name, target in result["targets"].items()
                if target["status"] == "ready"
            ),
            result["change_count"],
            result["mapped_change_count"],
            result["folder_count"],
            folder,
        )


class MediaServersTool:
    key = "media_servers"
    name = "Other media servers"
    description = (
        "Review verified changes from Activity before asking your configured servers to refresh."
    )
    help_topic = "plex"
    columns: tuple[str, ...] = ("Write", "Changes", "Servers")
    why_column = "Receipt and server replies"
    noun = "receipt"
    cancellable = False
    takes_query = True
    apply_kind = "read"
    apply_text = "Refresh servers"
    show_footnote = False
    full_tool_key = "media_servers_settings"
    full_tool_label = "Set up servers"
    filters = (
        ToolFilter(
            "scope",
            "Refresh scope",
            kind="choice",
            choices=(
                ("Recent writes", "recent"),
                ("One write", "one"),
                ("A folder", "folder"),
                ("Mapped recent writes", "mapped"),
            ),
            tooltip="Recent scopes use verified writes from the past seven days.",
        ),
        ToolFilter(
            "scope_value",
            "Receipt ID or local folder",
            placeholder="Receipt ID or local folder",
            tooltip="For One write, enter its receipt ID. For A folder, enter its absolute path.",
        ),
    )

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        query = query or {}
        scope = query.get("scope")
        if scope == "one":
            receipt = str(query.get("scope_value") or "").strip()
            if not _RECEIPT_ID.fullmatch(receipt):
                raise ValueError("Enter the exact receipt ID from Activity.")
            receipts = {receipt: "Selected write"}
        else:
            receipts = self._recent_receipts(service)
        folder = _selected_folder(query)
        count = len(receipts)
        progress(0, count, "Reading verified receipts")
        if not receipts or is_cancelled():
            return AuditOutcome(
                (), "No recent write receipts", "Choose an exact write from Activity.", 0
            )
        result = service.invoke(_PREVIEW, _arguments(list(receipts), folder))
        progress(count, count, "Read verified receipts and local server mappings")
        if result["status"] == "disabled":
            return AuditOutcome(
                (),
                "No media server is enabled",
                "Use Set up servers to enable a connection.",
                0,
                read=count,
                total=count,
            )
        rows = tuple(
            _receipt_row(item, receipts[item["operation_id"]], result["targets"])
            for item in result["items"]
            if scope != "mapped" or item["mapped_change_count"] > 0
        )
        eligible = sum(row.selectable for row in rows)
        headline = (
            f"{plural(eligible, 'receipt')} ready to preview"
            if eligible
            else "No verified writes match a server mapping"
        )
        note = (
            f"Checked {plural(count, 'receipt')} and their local server mappings. "
            "Saved replies describe each server's last check."
        )
        return AuditOutcome(rows, headline, note, eligible, read=count, total=count)

    @staticmethod
    def _recent_receipts(service: Any) -> dict[str, str]:
        result = service.invoke(
            "history.activity", {"filter": "file_changes", "limit": MAX_REFRESH_RECEIPTS}
        )
        since = datetime.now(UTC) - timedelta(days=7)
        receipts: dict[str, str] = {}
        for entry in result["entries"]:
            if not entry["writes_files"] or datetime.fromisoformat(entry["at"]) < since:
                continue
            for operation_id in entry["operation_ids"]:
                if _RECEIPT_ID.fullmatch(operation_id):
                    receipts.setdefault(operation_id, entry["title"])
                    if len(receipts) == MAX_REFRESH_RECEIPTS:
                        return receipts
        return receipts

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        folder = _selected_folder(query or {})
        result = service.invoke(_PREVIEW, _arguments([row.key for row in rows], folder))
        plan = _RefreshPlan.from_result(result, folder)
        if not plan.receipts or not plan.targets:
            return PreviewOutcome(None, 0, "No checked receipts match your server mappings.")
        notified = [
            item
            for item in plan.targets
            if item[0] not in {"Lidarr", "Navidrome"} and not _waits_for_exact_preview(item[0])
        ]
        requests = sum(count for _name, count, _changes in notified)
        targets = ", ".join(name for name, _count, _changes in notified)
        message = (
            f"Ready to send {plural(requests, 'refresh request')} to {targets}. "
            if requests
            else ""
        )
        if any(name == "Lidarr" for name, _count, _changes in plan.targets):
            message += "Ready to check Lidarr for tag writing. "
        if any(name == "JRiver" for name, _count, _changes in plan.targets):
            message += "JRiver's changes join its waiting changes for an exact preview. "
        if any(name.startswith("Kodi") for name, _count, _changes in plan.targets):
            message += "Kodi's changes join its waiting changes for an exact preview. "
        if any(name == "Navidrome" for name, _count, _changes in plan.targets):
            message += "Navidrome reads the changes with its next scan. "
        message += (
            f"{plan.mapped:,} of {plan.changes:,} changes match a server mapping "
            f"across {plural(plan.folders, 'local folder')} in the selected receipts. "
            "Music files stay as they are."
        )
        if plan.mapped < plan.changes:
            outside = plural(plan.changes - plan.mapped, "change")
            message += f" Left out {outside} outside the server mappings."
        if result["left_out"]:
            message += (
                f" Left out {plural(result['left_out'], 'receipt')} without verified changes."
            )
        lines = tuple(
            f"{name} · {plural(changes, 'mapped change')} · "
            + (
                "Tag-writing check"
                if name == "Lidarr"
                else "Read with the next scan"
                if name == "Navidrome"
                else "Waits for its exact preview"
                if _waits_for_exact_preview(name)
                else plural(count, "request")
            )
            for name, count, changes in plan.targets
        )
        return PreviewOutcome(None, len(plan.receipts), message, context=plan, lines=lines)

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        plan = preview.context
        if not isinstance(plan, _RefreshPlan):
            return ApplyOutcome("Preview the refresh again.", None)
        arguments = _arguments(list(plan.receipts), plan.folder)
        current = _RefreshPlan.from_result(service.invoke(_PREVIEW, arguments), plan.folder)
        if current != plan:
            return ApplyOutcome("The refresh scope changed. Preview it again.", None)
        progress(0, len(plan.targets), "Checking the mapped servers' changes")
        result = service.invoke("media_servers.refresh", arguments)
        progress(len(plan.targets), len(plan.targets), "Received the server results")
        lines = tuple(
            f"{_SERVER_NAMES.get(name, name.capitalize())} · {_refresh_result(name, outcome)}"
            for name, outcome in result["servers"].items()
        )
        receipt_count = result["receipt_count"]
        if not receipt_count:
            return ApplyOutcome("No verified changes remained to refresh.", None)
        left = len(plan.receipts) - receipt_count
        return ApplyOutcome(
            f"Refresh checked {plural(receipt_count, 'receipt')}. {left:,} left out. "
            "Music files stayed as they were.",
            None,
            receipt_count,
            lines=lines,
        )

    def undo(self, _service: Any, _operation_id: str) -> str:
        return "A server refresh does not change music files."

    def undo_spec(self, _outcome: ApplyOutcome) -> WriteConfirmationSpec:
        raise ValueError("A server refresh has no file changes to undo.")

    def choose(self, _service: Any, _row: ToolRow, _value: str) -> str:
        return "Choose which receipts to include."


def _refresh_result(name: str, outcome: Mapping[str, Any]) -> str:
    status = outcome["status"]
    if name == "navidrome" and status == "waiting":
        return "It reads the changes with its next scan"
    return _RESULT_TEXT.get(status, "Check the server")


def _selected_folder(query: Mapping[str, Any]) -> str | None:
    if query.get("scope") != "folder":
        return None
    folder = str(query.get("scope_value") or "")
    if not folder:
        raise ValueError("Enter an absolute local folder.")
    return folder


def _arguments(receipts: list[str], folder: str | None) -> dict[str, Any]:
    arguments: dict[str, Any] = {"operation_ids": receipts}
    if folder is not None:
        arguments["folder"] = folder
    return arguments


def _receipt_row(item: Mapping[str, Any], label: str, targets: Mapping[str, Any]) -> ToolRow:
    receipt = item["operation_id"]
    mapped = item["mapped_change_count"]
    changes = item["change_count"]
    folders = plural(item["folder_count"], "local folder")
    servers = item["mapped_servers"]
    why = [
        f"Receipt {receipt}",
        f"{mapped:,} of {changes:,} changes match server mappings in {folders}.",
    ]
    for name in servers:
        last = targets[name]["last_reply"]
        if last is None:
            why.append(f"{name} · No saved reply yet.")
        else:
            observed = _RESULT_TEXT.get(last["status"], "Check the server")
            at = datetime.fromisoformat(last["at"]).astimezone()
            why.append(f"{name} · Latest saved server-wide reply: {observed} · {at:%Y-%m-%d %H:%M}")
    return ToolRow(
        receipt,
        (label, f"{changes:,}", ", ".join(servers) or "No matching mapping"),
        "\n".join(why),
        selectable=bool(mapped),
    )
