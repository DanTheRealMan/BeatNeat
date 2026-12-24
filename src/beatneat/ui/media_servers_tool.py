"""Review verified write receipts before asking configured media servers to refresh."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from beatneat.automation.media_server_operations import MAX_REFRESH_RECEIPTS
from beatneat.ui import review_messages as msg
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import plural
from beatneat.ui.tool_run import ApplyOutcome, AuditOutcome, PreviewOutcome, ToolFilter, ToolRow
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_RECEIPT_ID = re.compile(r"[0-9a-f]{32}")
_PREVIEW = "media_servers.refresh.preview"
_RESULT_LABELS = {
    "accepted": msg.TOOL_RECEIPT_ACCEPTED,
    "clear": msg.TOOL_RECEIPT_CLEAR,
    "deferred": msg.TOOL_RECEIPT_DEFERRED,
    "not_configured": msg.TOOL_RECEIPT_NOT_CONFIGURED,
    "unmapped": msg.TOOL_RECEIPT_NONE,
    "credential_missing": msg.TOOL_RECEIPT_CREDENTIAL_MISSING,
    "partial": msg.TOOL_RECEIPT_PARTIAL,
    "failed": msg.TOOL_RECEIPT_FAILED,
    "ok": msg.TOOL_RECEIPT_OK,
    "warning": msg.TOOL_RECEIPT_WARNING,
    "unknown": msg.TOOL_RECEIPT_UNKNOWN,
    "unavailable": msg.TOOL_RECEIPT_UNAVAILABLE,
    "waiting": msg.TOOL_RECEIPT_WAITING,
    "already_waiting": msg.TOOL_RECEIPT_ALREADY_WAITING,
    "refused": msg.TOOL_RECEIPT_REFUSED,
    "disabled": msg.TOOL_RECEIPT_OFF,
}
# Audit and support history retain the original wording.
_RESULT_TEXT = {key: label.text for key, label in _RESULT_LABELS.items()}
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
    # 0.9.8: a refresh request has nothing to undo: no Undo step on the step rail.
    has_undo = False
    description = (
        "Review verified changes from Activity before asking your configured servers to refresh."
    )
    # 0.9.8: its own Help topic (it opened the Plex topic).
    help_topic = "media-servers"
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
                (),
                "No recent write receipts",
                "Choose an exact write from Activity.",
                0,
                display_summary=lambda: (msg.TOOL_RECEIPT_NO_RECENT(), msg.TOOL_RECEIPT_CHOOSE()),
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
                display_summary=lambda: (msg.TOOL_RECEIPT_DISABLED(), msg.TOOL_RECEIPT_ENABLE()),
            )
        rows = tuple(
            _receipt_row(
                item, receipts[item["operation_id"]], result["targets"], chosen=scope == "one"
            )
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
        return AuditOutcome(
            rows,
            headline,
            note,
            eligible,
            read=count,
            total=count,
            display_summary=lambda: (
                msg.TOOL_RECEIPT_READY(n=eligible) if eligible else msg.TOOL_RECEIPT_NO_WRITES(),
                msg.TOOL_RECEIPT_NOTE(n=count),
            ),
        )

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
            return PreviewOutcome(None, 0, msg.TOOL_REFRESH_NO_MATCHES())
        notified = [
            item
            for item in plan.targets
            if item[0] not in {"Lidarr", "Navidrome"} and not _waits_for_exact_preview(item[0])
        ]
        requests = sum(count for _name, count, _changes in notified)
        targets = ", ".join(name for name, _count, _changes in notified)
        sentences = []
        if requests:
            sentences.append(msg.TOOL_REFRESH_READY(n=requests, targets=targets))
        if any(name == "Lidarr" for name, _count, _changes in plan.targets):
            sentences.append(msg.TOOL_REFRESH_LIDARR())
        if any(name == "JRiver" for name, _count, _changes in plan.targets):
            sentences.append(msg.TOOL_REFRESH_JRIVER())
        if any(name.startswith("Kodi") for name, _count, _changes in plan.targets):
            sentences.append(msg.TOOL_REFRESH_KODI())
        if any(name == "Navidrome" for name, _count, _changes in plan.targets):
            sentences.append(msg.TOOL_REFRESH_NAVIDROME())
        sentences.append(
            msg.TOOL_REFRESH_SCOPE(n=plan.folders, count=plan.mapped, total=plan.changes)
        )
        if plan.mapped < plan.changes:
            sentences.append(msg.TOOL_REFRESH_OUTSIDE(n=plan.changes - plan.mapped))
        if result["left_out"]:
            sentences.append(msg.TOOL_REFRESH_MISSING(n=result["left_out"]))
        message = " ".join(sentences)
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
        return PreviewOutcome(
            None,
            len(plan.receipts),
            message,
            context=plan,
            lines=lines,
            refresh_operation="media_servers.refresh",
        )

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


def _receipt_row(
    item: Mapping[str, Any], label: str, targets: Mapping[str, Any], *, chosen: bool = False
) -> ToolRow:
    receipt = item["operation_id"]
    mapped = item["mapped_change_count"]
    changes = item["change_count"]
    folder_count = item["folder_count"]
    folders = plural(folder_count, "local folder")
    servers = item["mapped_servers"]
    why = [
        f"Receipt {receipt}",
        f"{mapped:,} of {changes:,} changes match server mappings in {folders}.",
    ]
    replies: list[tuple[str, str, str]] = []
    for name in servers:
        last = targets[name]["last_reply"]
        if last is None:
            why.append(f"{name} · No saved reply yet.")
            replies.append((name, "", ""))
        else:
            observed = _RESULT_TEXT.get(last["status"], "Check the server")
            at = datetime.fromisoformat(last["at"]).astimezone()
            why.append(f"{name} · Latest saved server-wide reply: {observed} · {at:%Y-%m-%d %H:%M}")
            replies.append((name, last["status"], f"{at:%Y-%m-%d %H:%M}"))

    def display_text(row: ToolRow) -> tuple[tuple[str, ...], str, str]:
        details = [
            msg.TOOL_RECEIPT_RECEIPT(key=receipt),
            msg.TOOL_RECEIPT_MATCHED(n=folder_count, count=mapped, total=changes),
        ]
        for server, status, when in replies:
            if when:
                state = _RESULT_LABELS.get(status, msg.TOOL_RECEIPT_CHECK)()
                details.append(f"{server} · {msg.TOOL_RECEIPT_LAST(result=state)} · {when}")
            else:
                details.append(f"{server} · {msg.TOOL_RECEIPT_NO_REPLY()}")
        cells = (
            msg.TOOL_RECEIPT_WRITE() if chosen else row.cells[0],
            row.cells[1],
            row.cells[2] if replies else msg.TOOL_RECEIPT_UNMAPPED(),
        )
        return cells, "\n".join(details), row.tooltip

    return ToolRow(
        receipt,
        (label, f"{changes:,}", ", ".join(servers) or "No matching mapping"),
        "\n".join(why),
        selectable=bool(mapped),
        display_text=display_text,
    )
