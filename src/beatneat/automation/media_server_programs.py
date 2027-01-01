"""The waiting changes of JRiver Media Center and Kodi, together (0.8.63, phase 1).

The shared operations (``media_servers.waiting``, ``.waiting.preview``, ``.waiting.send``,
``.follow_up.undo`` and ``.history_copy``) cover both programs:

* **Waiting**: each program's follow-ups still to send, and how many changes Navidrome hasn't
  read (``automation/navidrome_operations``: it has nothing to preview or send).
* **Preview**: one exact preview and one confirmation for the programs with waiting changes
  (``server`` narrows it to one). With one program the document is that program's own, as
  before; with both its lines carry the program's name.
* **Send**: every follow-up previewed with the confirmation, JRiver first, with one counted
  progress. A Pause stops between lines; Continue sends the same confirmation and picks up at
  the first unfinished line of each program.
* **Undo**: the follow-up's own program, named in its journal.
* **History copy**: JRiver, then each Kodi library, with one checkpoint for a Pause.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final
from uuid import uuid4

from beatneat.application.media_server_follow_up_recovery import (
    FINISHED_STEPS,
    line_backups,
    line_states,
)
from beatneat.automation.jriver_operations import JRiverOperations
from beatneat.automation.kodi_operations import KodiOperations
from beatneat.automation.navidrome_operations import NavidromeOperations
from beatneat.db.media_server_follow_up import (
    STEP_STATES,
    MediaServerFollowUpJournal,
    latest_preview,
)

type Progress = Callable[[int, int, str], None]
type Program = JRiverOperations | KodiOperations
PROGRAMS: Final = ("jriver", "kodi")
_STATUS_ORDER: Final = ("paused", "stopped", "waiting", "refused", "partial", "completed")
# 0.8.64 (bus 0108): what a send JRiver cut off adds to its result, so its run pauses itself.
_SELF_PAUSE_KEYS: Final = ("paused", "stop_reason", "message")


class MediaServerPrograms:
    """The shared follow-up operations over JRiver's and Kodi's (see the module)."""

    def __init__(
        self,
        jriver: JRiverOperations | None,
        kodi: KodiOperations | None,
        navidrome: NavidromeOperations | None = None,
    ) -> None:
        self.jriver = jriver
        self.kodi = kodi
        self.navidrome = navidrome

    def _available(self) -> dict[str, Program]:
        found: dict[str, Program] = {}
        if self.jriver is not None:
            found["jriver"] = self.jriver
        if self.kodi is not None:
            found["kodi"] = self.kodi
        return found

    @staticmethod
    def _journal(program: Program) -> MediaServerFollowUpJournal:
        return program.follow_up.journal

    def _program(self, server: str) -> Program:
        found = self._available().get(server)
        if found is None:
            raise ValueError("Name jriver or kodi.")
        return found

    # ---- waiting -----------------------------------------------------------------------------
    def waiting(self) -> dict[str, Any]:
        servers: dict[str, Any] = {}
        if self.jriver is not None:
            servers["jriver"] = self.jriver.follow_up.waiting()
        if self.kodi is not None:
            servers["kodi"] = self.kodi.follow_up.waiting()
        if self.navidrome is not None and self.navidrome.enabled():
            servers["navidrome"] = self.navidrome.waiting()
        return {"servers": servers}

    # ---- preview -----------------------------------------------------------------------------
    def preview(
        self, follow_up_ids: Sequence[str] | None = None, *, server: str | None = None
    ) -> dict[str, Any]:
        if server is not None:
            chosen: list[str] = [server] if server in PROGRAMS else []
            if not chosen or chosen[0] not in self._available():
                raise ValueError("Name jriver or kodi.")
        else:
            enabled = [name for name, program in self._available().items() if program.enabled()]
            waiting = self.waiting()["servers"]
            chosen = [name for name in enabled if waiting.get(name, {}).get("items")]
            if not chosen:
                chosen = enabled[:1] or list(self._available())[:1]
        if not chosen:
            raise ValueError("No media server program is available here.")
        confirmation = uuid4().hex
        documents: dict[str, dict[str, Any]] = {}
        for name in chosen:
            program = self._program(name)
            documents[name] = program.preview_waiting(follow_up_ids, confirmation_id=confirmation)
            if name == "jriver" and documents[name].get("status") == "paused":
                # Resume the saved confirmation before issuing a preview for other changes.
                return {**documents[name], "server": name, "servers": [name]}
        if len(documents) == 1:
            ((name, document),) = documents.items()
            return {**document, "server": name, "servers": [name]}
        return _merged(documents, confirmation)

    # ---- send --------------------------------------------------------------------------------
    def _owners(self, confirmation_id: str) -> dict[str, int]:
        """The programs whose open follow-ups carry the confirmation, and their line counts.
        Both programs use the shared journal's open list, including cut-off sends."""

        found: list[tuple[str, Any, Any]] = []
        if self.jriver is not None:
            journal = self.jriver.follow_up.journal
            found += [
                ("jriver", journal, entry)
                for entry in journal.with_confirmation(confirmation_id)
                if entry.started.get("server") == "jriver"
            ]
        if self.kodi is not None:
            journal = self.kodi.follow_up.journal
            found += [
                ("kodi", journal, entry)
                for _view, entry in self.kodi.follow_up.entries_for(confirmation_id)
            ]
        owners: dict[str, int] = {}
        for server, journal, entry in found:
            preview = latest_preview(journal.events(entry.entry_id))
            lines = (preview.details.get("lines") if preview else None) or ()
            owners[server] = owners.get(server, 0) + sum(
                1 for line in lines if line.get("action") != "report"
            )
        return owners

    def send(
        self,
        confirmation_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
        continuing: bool = False,
    ) -> dict[str, Any]:
        owners = self._owners(confirmation_id)
        journal_started = False
        prior = 0
        prior_partial = False
        prior_undo_ids: list[str] = []
        program = self.jriver or self.kodi
        if continuing and program is not None:
            journal = self._journal(program)
            for entry in journal.confirmed_entries(confirmation_id):
                events = journal.events(entry.entry_id)
                journal_started |= any(
                    event.event_type in STEP_STATES or event.event_type == "STOPPED"
                    for event in events
                )
                if entry.state == "COMPLETED" and not entry.outcome.get("cancelled"):
                    for state in line_states(events).values():
                        if state in FINISHED_STEPS:
                            prior += 1
                            prior_partial |= state != "ENTRY_APPLIED"
                    if line_backups(events):
                        prior_undo_ids.append(entry.entry_id)
        if not owners:
            if prior:
                return {
                    "status": "partial" if prior_partial else "completed",
                    "follow_ups": [],
                    "done_count": prior,
                    "line_count": prior,
                    "undo": {
                        "operation": "media_servers.follow_up.undo",
                        "follow_up_ids": prior_undo_ids,
                    },
                }
            # Nothing open carries it: the program says so in its own words.
            if program is None:
                raise ValueError("No media server program is available here.")
            return program.send_waiting(
                confirmation_id, is_cancelled=is_cancelled, progress=progress
            )
        total = prior + sum(owners.values())
        base = prior
        results: dict[str, dict[str, Any]] = {}
        for name in PROGRAMS:
            if name not in owners:
                continue
            program = self._program(name)
            results[name] = program.send_waiting(
                confirmation_id,
                is_cancelled=is_cancelled,
                progress=_offset(progress, base, total),
                continuing=journal_started,
            )
            base += owners[name]
            if results[name].get("status") in {"paused", "stopped"}:
                break  # a Pause: Continue sends the same confirmation
            # A closed program's changes wait; the other program's still go.
        if len(results) == 1 and len(owners) == 1 and not prior:
            ((name, result),) = results.items()
            return {**result, "server": name}
        statuses = [str(result.get("status")) for result in results.values()]
        if prior_partial:
            statuses.append("partial")
        if len(results) < len(owners) and not {"paused", "stopped"} & set(statuses):
            statuses.append("waiting")
        status = next((item for item in _STATUS_ORDER if item in statuses), "completed")
        paused_itself = next(
            (result for result in results.values() if result.get("paused") is True), None
        )
        return {
            "status": status,
            **(
                {key: paused_itself[key] for key in _SELF_PAUSE_KEYS if key in paused_itself}
                if paused_itself is not None
                else {}
            ),
            "servers": results,
            "follow_ups": [
                {**item, "server": name}
                for name, result in results.items()
                for item in result.get("follow_ups") or ()
            ],
            "done_count": prior
            + sum(int(result.get("done_count") or 0) for result in results.values()),
            "line_count": total,
            "undo": {
                "operation": "media_servers.follow_up.undo",
                "follow_up_ids": [
                    *prior_undo_ids,
                    *(
                        value
                        for result in results.values()
                        for value in (result.get("undo") or {}).get("follow_up_ids") or ()
                    ),
                ],
            },
        }

    # ---- Undo --------------------------------------------------------------------------------
    def undo(self, follow_up_id: str) -> dict[str, Any]:
        for name, program in self._available().items():
            events = self._journal(program).events(follow_up_id)
            if events:
                server = events[0].details.get("server")
                return self._program(str(server) if server in PROGRAMS else name).undo(follow_up_id)
        fallback = self.jriver or self.kodi
        if fallback is None:
            raise ValueError("No media server program is available here.")
        return fallback.undo(follow_up_id)

    # ---- the history copy --------------------------------------------------------------------
    def copy_history(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
        checkpoint: Mapping[str, Any] | None = None,
        save_checkpoint: Callable[[Mapping[str, Any]], None] | None = None,
        restart_count: int = 0,
    ) -> dict[str, Any]:
        """JRiver's copy, then each Kodi library's; one checkpoint keeps both positions."""

        state: dict[str, Any] = dict(checkpoint or {})
        if "copy_id" in state or "next" in state:
            state = {"jriver": state}
        results: dict[str, dict[str, Any]] = {}
        enabled = [name for name, program in self._available().items() if program.enabled()]
        for name in PROGRAMS:
            if name not in enabled or (state.get(name) or {}).get("done"):
                continue

            def save(value: Mapping[str, Any], name: str = name) -> None:
                state[name] = dict(value)
                if save_checkpoint is not None:
                    save_checkpoint(state)

            mine = state.get(name)
            if name == "jriver" and self.jriver is not None:
                result = self.jriver.copy_history(
                    is_cancelled=is_cancelled,
                    progress=progress,
                    checkpoint=mine if isinstance(mine, Mapping) else None,
                    save_checkpoint=save,
                    restart_count=restart_count,
                )
            elif self.kodi is not None:
                result = self.kodi.copy_history(
                    is_cancelled=is_cancelled,
                    progress=progress,
                    checkpoint=mine if isinstance(mine, Mapping) else None,
                    save_checkpoint=save,
                )
            else:
                continue
            results[name] = result
            if result.get("status") == "stopped":
                break
            state[name] = {"done": True}
            if save_checkpoint is not None:
                save_checkpoint(state)
        if not results:
            if self.jriver is not None and not enabled:
                return self.jriver.copy_history(
                    is_cancelled=is_cancelled, progress=progress, restart_count=restart_count
                )
            return {"status": "disabled"}
        if len(results) == 1:
            ((name, result),) = results.items()
            return {**result, "server": name}
        statuses = {str(result.get("status")) for result in results.values()}
        return {
            "status": "stopped"
            if "stopped" in statuses
            else "completed"
            if statuses <= {"completed"}
            else "partial",
            "servers": results,
            "entry_count": sum(int(result.get("entry_count") or 0) for result in results.values()),
        }

    # ---- the retry ---------------------------------------------------------------------------
    def retry_tick(self) -> dict[str, Any]:
        return {name: program.retry_tick() for name, program in self._available().items()}


def _offset(progress: Progress | None, base: int, total: int) -> Progress | None:
    if progress is None:
        return None

    def report(done: int, _total: int, label: str) -> None:
        progress(min(total, base + done), total, label)

    return report


def _merged(documents: Mapping[str, Mapping[str, Any]], confirmation: str) -> dict[str, Any]:
    lines = [
        {**line, "server": name}
        for name, document in documents.items()
        for line in document.get("lines") or ()
    ]
    ready = any(document.get("confirmation_id") for document in documents.values())
    statuses = {str(document.get("status")) for document in documents.values()}
    return {
        "status": "ready" if ready else "stopped_only" if "stopped_only" in statuses else "waiting",
        "confirmation_id": confirmation if ready else None,
        "expires_at": next(
            (
                document["expires_at"]
                for document in documents.values()
                if document.get("expires_at")
            ),
            None,
        ),
        "servers": list(documents),
        "by_server": dict(documents),
        "lines": lines,
        "line_count": len(lines),
        "headline": " ".join(
            str(document.get("headline") or document.get("message") or "")
            for document in documents.values()
        ).strip(),
        "counts": {name: document.get("counts") or {} for name, document in documents.items()},
        "follow_up_ids": [
            value
            for document in documents.values()
            for value in document.get("follow_up_ids") or ()
        ],
        "sends": all(document.get("sends", True) for document in documents.values()),
    }


__all__ = ["PROGRAMS", "MediaServerPrograms"]
