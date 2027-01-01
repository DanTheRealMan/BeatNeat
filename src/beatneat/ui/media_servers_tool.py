"""Tools > Media servers > All servers > Refresh after writes: ask the servers to read again.

**Check** reads the verified writes of the past seven days, one write or one folder, and which
servers share their files (``media_servers.refresh.preview``: nothing is sent). **Refresh servers**
sends one request for all of them (``media_servers.refresh``). It changes no data, so it asks no
question and has no Undo; JRiver's and Kodi's changes wait for their own exact preview instead.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from types import MappingProxyType
from typing import Any, Final

from beatneat.application.server_checks import REFRESH_CHECK, REFRESH_PART_CHECK
from beatneat.automation.media_server_operations import MAX_REFRESH_RECEIPTS
from beatneat.messages import Catalog, current_catalog, display_number, load_catalog
from beatneat.ui import messages_tools_plex as notes
from beatneat.ui import review_messages as words
from beatneat.ui.media_servers_page import (
    OUTSIDE,
    REFRESH,
    RefreshAnswers,
    ServerTask,
    answer_words,
)
from beatneat.ui.named_files import NAMED, all_listed, folder_is_gone, with_all
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import mapping, plural
from beatneat.ui.tool_left_open import LeftOpen
from beatneat.ui.tool_model import (
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolFilter,
    ToolRow,
    Why,
)
from beatneat.ui.tool_status_line import ago
from beatneat.ui.tool_suggestions import Suggestion, folded
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_RECEIPT_ID = re.compile(r"[0-9a-f]{32}")
_PREVIEW = "media_servers.refresh.preview"
# Neither a request nor a failed attempt. A settings check cannot accept a refresh.
_OTHER_REPLIES: Final = frozenset(
    {"ok", "checked", "clear", "shared_library", "unmapped", "no_changes", "disabled"}
)
# The answers of a program whose changes wait for their own exact preview.
_WAITS: Final = frozenset({"waiting", "already_waiting"})
_CAN: Final = "can"
_CANNOT: Final = "cannot"
_SERVER_NAMES: Final = {"jriver": "JRiver", "kodi": "Kodi"}


@dataclass(frozen=True, slots=True)
class _RefreshPlan:
    receipts: tuple[str, ...]
    targets: tuple[tuple[str, int, int], ...]
    changes: int
    mapped: int
    folders: int
    folder: str | None
    staged: tuple[str, ...]
    # Writes that a new look no longer finds as the list shows them. They are not sent.
    left: int = field(default=0, compare=False)

    @classmethod
    def from_result(
        cls, result: Mapping[str, Any], folder: str | None, left: int = 0
    ) -> _RefreshPlan:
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
            tuple(
                name
                for name, target in result["targets"].items()
                if target["status"] == "ready"
                and (
                    target.get("exact_preview")
                    or name in {"JRiver", "Kodi"}
                    or name.startswith("Kodi (")
                )
            ),
            left,
        )

    def lines(self, catalog: Catalog | None = None) -> tuple[str, ...]:
        return tuple(
            _plan_line(*target, staged=target[0] in self.staged, catalog=catalog)
            for target in self.targets
        )


def _in_chip(row: ToolRow, value: str) -> bool:
    return row.selectable == (value == _CAN)


class MediaServersTool(ServerTask):
    key = "media_servers"
    task = REFRESH
    description = words.SERVERS_REFRESH_START.text
    start_text = words.SERVERS_REFRESH_START.text
    touches = ("server", "no_undo")
    has_undo = False
    # We read these receipts to exclude them. Older receipts beyond the limit were never read.
    read_exclusions = (OUTSIDE, "unverified")
    reason_words = MappingProxyType(
        {**ServerTask.reason_words, "unverified": words.TOOL_REFRESH_MISSING}
    )
    columns: tuple[str, ...] = (
        words.SERVERS_WRITE.text,
        words.SERVERS_CHANGES.text,
        words.SERVERS_SERVERS.text,
    )
    change_column = words.SERVERS_SERVERS.text
    column_widths = (420, 80, 260)
    noun = "write"
    cancellable = False
    # A refresh cannot be recalled. Confirm the named targets before sending.
    apply_kind = "read"
    filters = (
        ToolFilter(
            "scope",
            words.SERVERS_AFTER.text,
            kind="cards",
            choices=(
                (words.SERVERS_RECENT.text, "recent"),
                (words.SERVERS_ONE.text, "one"),
                (words.SERVERS_FOLDER.text, "folder"),
            ),
            notes=(
                words.SERVERS_RECENT_NOTE.text,
                words.SERVERS_ONE_NOTE.text,
                words.SERVERS_FOLDER_NOTE.text,
            ),
        ),
        ToolFilter(
            "scope_value",
            words.SERVERS_WHICH.text,
            placeholder=words.SERVERS_WHICH_HINT.text,
            tooltip=words.SERVERS_WHICH_TIP.text,
            browse="folder",
        ),
        ToolFilter(
            "show",
            words.SERVERS_SHOW.text,
            kind="chips",
            choices=with_all(
                ((words.SERVERS_CAN.text, _CAN), (words.SERVERS_CANNOT.text, _CANNOT))
            ),
            match=_in_chip,
            named=NAMED,
        ),
    )

    def __init__(self) -> None:
        # Why the last check had nothing to look at (the heading says so).
        self._nothing: Callable[[], str] | None = None
        # Whether the last check was for one write or one folder.
        self._part = False

    @property
    def audit_key(self) -> str:
        return REFRESH_PART_CHECK if self._part else REFRESH_CHECK

    @property
    def server_name(self) -> str:
        return words.SERVERS_TOUCHED()

    def whole_scope(self, query: Mapping[str, Any]) -> bool:
        return (
            query.get("scope", "recent") == "recent"
            and not self._part
            and "older" not in self.unread
        )

    def scope_text(self, query: Mapping[str, Any]) -> str:
        chosen = {
            "recent": words.SERVERS_RECENT,
            "one": words.SERVERS_ONE,
            "folder": words.SERVERS_FOLDER,
        }.get(str(query.get("scope") or ""), words.TOOL_PAGE_FACT_CHOOSE)
        return chosen()

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        del is_cancelled
        self._nothing = None
        query = query or {}
        scope = query.get("scope")
        self._part = scope in {"one", "folder"}
        if scope == "one":
            receipt = str(query.get("scope_value") or "").strip()
            if not _RECEIPT_ID.fullmatch(receipt):
                raise ValueError(words.SERVERS_ID_NEEDED())
            receipts, more = {receipt: words.SERVERS_THIS_WRITE()}, 0
        else:
            receipts, more = self._recent_receipts(service)
        folder = _selected_folder(query)
        count = len(receipts)
        progress(0, count, "")
        if not receipts:
            self._nothing = None if more else words.SERVERS_NO_WRITES
            return self.ended(
                AuditOutcome(
                    (), "No recent writes", words.SERVERS_NO_WRITES_NOTE(), 0, counts=_counts(())
                ),
                unread={"older": more},
                compared=False,
            )
        result = service.invoke(_PREVIEW, _arguments(list(receipts), folder))
        progress(count, count, "")
        if result["status"] == "disabled":
            self._nothing = words.SERVERS_NONE
            return self.ended(
                AuditOutcome(
                    (),
                    "No media server is set up",
                    words.SERVERS_NONE_NOTE(),
                    0,
                    read=count,
                    total=count,
                    counts=_counts(()),
                )
            )
        rows = tuple(
            _receipt_row(item, receipts[item["operation_id"]], result["targets"])
            for item in result["items"]
        )
        found = sum(row.selectable for row in rows)
        note = words.SERVERS_WRITES_READ(n=count)
        if more:
            note += " " + words.SERVERS_WRITES_LIMIT(n=count)
        # A write whose files can't be read from its journal is in no list. One that changed files
        # only in other folders isn't either, and is none of this folder's.
        elsewhere = int(result.get("in_other_folders") or 0)
        if unread := max(count - len(rows) - elsewhere, 0):
            note += " " + words.TOOL_REFRESH_MISSING(n=unread)
        elif not rows and elsewhere and not more:
            self._nothing = words.SERVERS_WRITES_ELSEWHERE
        # Writes of a folder that was moved away since can still be sent, so it is asked last.
        if folder is not None and not rows and folder_is_gone(folder):
            self._nothing = partial(words.TOOL_ANSWERS_NO_FOLDER_AT, folder=folder.strip())
        outcome = AuditOutcome(
            rows,
            # The saved record of the last check stays in English.
            f"{plural(found, 'write')} can be sent" if found else "No write can be sent",
            note,
            found,
            read=count + more,
            total=count + more,
            counts=_counts(rows),
        )
        return self.ended(
            # 0.9.10: who chose one write or a folder sees all of its writes at once.
            all_listed(outcome) if self._part else outcome,
            unread={OUTSIDE: len(rows) - found, "unverified": unread, "older": more},
            compared=bool(rows),
        )

    def review_left(self, left: LeftOpen) -> str:
        return left.words(self.reason_words)

    def found_text(self, found: int) -> str:
        if self._nothing is not None:
            return self._nothing()
        if found:
            return words.SERVERS_WRITES(n=found)
        # "No write is in a folder your servers share" names what lies outside itself.
        none = self.unread.keys() <= {OUTSIDE}
        return words.SERVERS_WRITES_NONE() if none else self.nothing_found(words.SERVERS_REST)

    def open_text(self, found: int, checked: int, left: str) -> str:
        if not found and self.unread.keys() <= {OUTSIDE}:
            return self.found_text(found)
        return super().open_text(found, checked, left)

    @staticmethod
    def _recent_receipts(
        service: Any, *, choices: list[Suggestion] | None = None
    ) -> tuple[dict[str, str], int]:
        """The newest writes of the past seven days with their names, and how many of that time
        there are beyond the limit (at least)."""

        result = service.invoke(
            "history.activity", {"filter": "file_changes", "limit": MAX_REFRESH_RECEIPTS}
        )
        since = datetime.now(UTC) - timedelta(days=7)
        receipts: dict[str, str] = {}
        more: set[str] = set()
        entries = result["entries"]
        for entry in entries:
            if not entry["writes_files"] or datetime.fromisoformat(entry["at"]) < since:
                continue
            when = datetime.fromisoformat(entry["at"]).astimezone().strftime("%x %H:%M:%S")
            for index, operation_id in enumerate(entry["operation_ids"], 1):
                if not _RECEIPT_ID.fullmatch(operation_id):
                    continue
                if operation_id in receipts or len(receipts) < MAX_REFRESH_RECEIPTS:
                    label = str(entry["title"])
                    if len(entry["operation_ids"]) > 1:
                        label = notes.SERVERS_WRITE_PART(n=index)
                        tracks = entry.get("tracks") or []
                        if len(tracks) == len(entry["operation_ids"]):
                            label += " · " + str(tracks[index - 1].get("title") or "")
                    if (
                        choices is not None
                        and operation_id not in receipts
                        and entry.get("outcome") == "done"
                    ):
                        songs = entry.get("tracks") or []
                        if len(entry["operation_ids"]) > 1:
                            songs = (
                                [songs[index - 1]]
                                if len(songs) == len(entry["operation_ids"])
                                else []
                            )
                        details = " ".join(
                            str(track.get(field) or "")
                            for track in songs
                            for field in ("title", "detail", "path")
                        )
                        title = " · ".join((operation_id, when, label))
                        if songs and len(songs) == 1:
                            title += " · " + str(
                                songs[0].get("title") or songs[0].get("path") or ""
                            )
                        choices.append(
                            Suggestion(
                                operation_id,
                                operation_id,
                                title,
                                folded(
                                    " ".join(
                                        (
                                            title,
                                            str(entry["at"]),
                                            str(entry.get("detail") or ""),
                                            details,
                                        )
                                    )
                                ),
                            )
                        )
                    receipts.setdefault(operation_id, f"{label} · {when}")
                else:
                    more.add(operation_id)
        # Activity has more rows than it gave, and the last one is not older than the seven days.
        cut = (
            bool(result.get("truncated"))
            and bool(entries)
            and datetime.fromisoformat(entries[-1]["at"]) >= since
        )
        return receipts, max(len(more), int(cut))

    @staticmethod
    def receipt_choices(service: Any) -> tuple[Suggestion, ...]:
        choices: list[Suggestion] = []
        MediaServersTool._recent_receipts(service, choices=choices)
        return tuple(choices)

    def why(self, row: ToolRow) -> Why:
        item = mapping(row.payload)
        mapped, changes = int(item["mapped_change_count"]), int(item["change_count"])
        return Why(
            title=row.cells[0],
            text=words.SERVERS_WHY(count=mapped, n=changes) if mapped else words.SERVERS_WHY_NOT(),
            facts=tuple(item["answers"]),
            technical=((words.SERVERS_RECEIPT(), row.key),),
        )

    def apply_label(self, count: int) -> str:
        return words.SERVERS_APPLY(n=count)

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        folder = _selected_folder(query or {})
        result = service.invoke(_PREVIEW, _arguments([row.key for row in rows], folder))
        if result["status"] == "disabled":
            return PreviewOutcome(None, 0, f"{words.SERVERS_NONE()}. {words.SERVERS_NONE_NOTE()}")
        now = {item["operation_id"]: _shown(item) for item in result["items"]}
        same = [row.key for row in rows if now.get(row.key) == _shown(mapping(row.payload))]
        left = len(rows) - len(same)
        if left and same:
            result = service.invoke(_PREVIEW, _arguments(same, folder))
        plan = _RefreshPlan.from_result(result, folder, left)
        if not same or not plan.receipts or not plan.targets:
            return PreviewOutcome(
                None, 0, words.SERVERS_LEFT(n=left) if left else words.TOOL_REFRESH_NO_MATCHES()
            )
        return PreviewOutcome(
            WriteConfirmationSpec(
                title=notes.SERVERS_SEND_QUESTION(),
                eyebrow=words.SERVERS_REFRESH(),
                summary=_plan_words(plan, int(result["left_out"])),
                scope=", ".join(name for name, _, _ in plan.targets),
                rows=(),
                steps=plan.lines(),
                no_undo=True,
                kind="change",
                reversibility=notes.SERVERS_SEND_NOTE(),
                confirm_label=notes.SERVERS_SEND_BUTTON(),
            ),
            len(plan.receipts),
            _plan_words(plan, int(result["left_out"])),
            context=plan,
            lines=plan.lines(load_catalog("en")),
            refresh_operation="media_servers.refresh",
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        plan = preview.context
        if not isinstance(plan, _RefreshPlan):
            return ApplyOutcome(words.SERVERS_CHECK_AGAIN(), None)
        arguments = _arguments(list(plan.receipts), plan.folder)
        current = _RefreshPlan.from_result(service.invoke(_PREVIEW, arguments), plan.folder)
        if current != plan:
            return ApplyOutcome(words.SERVERS_CHECK_AGAIN(), None)
        recipients = " · ".join(plan.lines())
        progress(0, len(plan.targets), recipients)
        result = service.invoke("media_servers.refresh", arguments)
        progress(len(plan.targets), len(plan.targets), recipients)
        if result.get("cancelled"):  # its run on the server was cancelled before it started
            return ApplyOutcome(words.SERVERS_CANCELLED(), None)
        count = int(result["receipt_count"])
        if not count:
            return ApplyOutcome(words.SERVERS_DONE_NONE(), None)
        # The service returns one answer for Kodi as a whole. Keep the confirmed device
        # names with it, without counting the same answer once per device.
        devices = [name for name in plan.staged if name != "JRiver"]
        names = {**_SERVER_NAMES, "kodi": ", ".join(devices) or "Kodi"}
        answers = [
            (names.get(key, key.capitalize()), str(outcome["status"]))
            for key, outcome in result["servers"].items()
        ]
        # Receipt count is the number considered, even if no server accepted a request.
        accepted = sum(state == "accepted" for _, state in answers)
        waiting = sum(state in _WAITS for _, state in answers)
        problems = tuple(
            words.SERVERS_PROBLEM(server=name, answer=answer_words(name, state))
            for name, state in answers
            if state not in _OTHER_REPLIES
            and state not in _WAITS
            and state not in {"accepted", "deferred"}
        )
        waiting += sum(state == "deferred" for _, state in answers)
        message = notes.SERVERS_LATEST(accepted=accepted, queued=waiting, failed=len(problems))
        if accepted:
            message += " " + words.SERVERS_DONE(n=count)
        replies = {name: _reply(name, state) for name, state in answers}
        if devices and "kodi" in result["servers"]:
            replies.update({name: replies[names["kodi"]] for name in devices})
        details = tuple(
            f"{name} · {replies.get(name, words.SERVERS_NO_ANSWER_YET())}"
            for name, _, _ in plan.targets
        )
        if waits := [name for name, state in answers if name != "Navidrome" and state in _WAITS]:
            message += " " + words.SERVERS_DONE_WAITS(servers=", ".join(waits))
        if left := len(plan.receipts) - count:
            message += " " + words.TOOL_REFRESH_MISSING(n=left)
        if plan.left:
            message += " " + words.SERVERS_LEFT(n=plan.left)
        return ApplyOutcome(
            " ".join((message, *details)),
            None,
            count if accepted else 0,
            context=RefreshAnswers(plan.receipts, replies),
            problems=problems,
            lines=details,
        )

    def undo(self, _service: Any, _operation_id: str) -> str:
        return words.SERVERS_NO_UNDO()

    def undo_spec(self, _outcome: ApplyOutcome) -> WriteConfirmationSpec:
        raise ValueError(words.SERVERS_NO_UNDO())

    def choose(self, _service: Any, _row: ToolRow, _value: str) -> str:
        return words.SERVERS_REFRESH_START()


def _shown(item: Mapping[str, Any]) -> tuple[int, int, tuple[str, ...]]:
    """What the list says about a write: its files, how many are shared, and the servers."""

    return (
        int(item["change_count"]),
        int(item["mapped_change_count"]),
        tuple(item["mapped_servers"]),
    )


def _counts(rows: Sequence[ToolRow]) -> dict[str, int]:
    can = sum(row.selectable for row in rows)
    return {_CAN: can, _CANNOT: len(rows) - can}


def _reply(name: str, state: str) -> str:
    if name == "Navidrome" and state == "waiting":
        return words.SERVERS_DO_NAVIDROME()
    return answer_words(name, state)


def _plan_words(plan: _RefreshPlan, left_out: int) -> str:
    """What the request does, for each kind of server it reaches."""

    names = [name for name, _requests, _changes in plan.targets]
    told = [
        (name, requests)
        for name, requests, _changes in plan.targets
        if name not in {"Lidarr", "Navidrome"} and name not in plan.staged
    ]
    requests = sum(count for _name, count in told)
    sentences = []
    if requests:
        sentences.append(
            words.TOOL_REFRESH_READY(n=requests, targets=", ".join(name for name, _ in told))
        )
    if "Lidarr" in names:
        sentences.append(words.TOOL_REFRESH_LIDARR())
    if plan.staged:
        sentences.append(notes.SERVERS_STAGED(servers=", ".join(plan.staged)))
    if "Navidrome" in names:
        sentences.append(words.TOOL_REFRESH_NAVIDROME())
    sentences.append(
        words.TOOL_REFRESH_SCOPE(n=plan.folders, count=plan.mapped, total=plan.changes)
    )
    if plan.mapped < plan.changes:
        sentences.append(words.TOOL_REFRESH_OUTSIDE(n=plan.changes - plan.mapped))
    if left_out:
        sentences.append(words.TOOL_REFRESH_MISSING(n=left_out))
    return " ".join(sentences)


def _plan_line(
    name: str, requests: int, changes: int, *, staged: bool, catalog: Catalog | None = None
) -> str:
    """Translate the confirmation step. The log supplies its own English catalog."""

    render = (catalog or current_catalog()).render
    what = (
        render(notes.SERVERS_PLAN_TAGS)
        if name == "Lidarr"
        else render(notes.SERVERS_PLAN_SCAN)
        if name == "Navidrome"
        else render(notes.SERVERS_PLAN_WAIT)
        if staged
        else render(notes.SERVERS_PLAN_REQUESTS, n=requests)
    )
    return f"{name} · {render(notes.SERVERS_PLAN_CHANGES, n=changes)} · {what}"


def _selected_folder(query: Mapping[str, Any]) -> str | None:
    if query.get("scope") != "folder":
        return None
    folder = str(query.get("scope_value") or "")
    if not folder.strip():
        raise ValueError(words.SERVERS_FOLDER_NEEDED())
    return folder


def _arguments(receipts: list[str], folder: str | None) -> dict[str, Any]:
    arguments: dict[str, Any] = {"operation_ids": receipts}
    if folder is not None:
        arguments["folder"] = folder
    return arguments


def _receipt_row(item: Mapping[str, Any], label: str, targets: Mapping[str, Any]) -> ToolRow:
    servers = tuple(item["mapped_servers"])
    answers = []
    for name in servers:
        last = mapping(targets.get(name)).get("last_reply")
        if last is None:
            answers.append((name, words.SERVERS_NO_ANSWER_YET()))
        else:
            when = ago(datetime.fromisoformat(last["at"]))
            answers.append((name, f"{answer_words(name, last['status'])} · {when}"))
    mapped = bool(item["mapped_change_count"])
    return ToolRow(
        item["operation_id"],
        (label, display_number(item["change_count"]), ", ".join(servers)),
        "",
        selectable=mapped,
        starts_unchecked=True,  # a request that was sent can't be taken back
        payload={**item, "answers": answers},
        unread=not mapped,
        left_out="" if mapped else words.SERVERS_CANNOT(),
    )


__all__ = ["MediaServersTool"]
