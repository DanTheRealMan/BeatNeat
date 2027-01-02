"""Duplicates' builder, and the controller of Fingerprint look-alikes (``LookAlikesPage``).

``LookAlikesController`` builds the Duplicates workspace: ``DuplicatesWorkspace`` with the 0.8.10
``DuplicatesController`` (the groups of copies, their comparison and Remove N copies…, which stay
on the window as ``window.duplicates_workspace`` and ``window.duplicates_controller``).

It also answers the page of Fingerprint look-alikes (0.9.10), in Tools:

* **Check** reads every group of the chosen scope (``application/look_alikes.LookAlikeCheck``) off
  the GUI thread, a part at a time: Pause and Cancel stop it between two parts. The newest check
  wins. Nothing is read before the person asks.
* **Remove N copies…** takes the way of Duplicates (``library.duplicates.remove``, with the
  groups as the person decided them): its preview reads every named file again, leaves out a
  group that changed since the check, and lists what goes along (playlist places, ratings, plays,
  files beside a copy). One question names it all, then the groups go one after the other.
* **Undo** puts back the copies of the last removal that are in the recovery folder, and what
  went along with them, through the byte-verified restore that Library and Activity use too
  (``library_delete_controller``). What did not come back stands on the page.
* **Compare the bytes** of one group, and Play, Stop and switching between copies through the
  window's player.

Its two jobs are on the job base (0.8.22, 0.8.61): ``exact_job`` (key ``exact_duplicate``: one
group's bytes, Cancel only) and ``dedupe_job`` (``auto_deduplicate``: Pause between groups, each
group's removals complete or not started, Continue removes the groups a Pause left from the
confirmed plan, and Cancel forgets them; the removals made stay, with Undo). The page's run line
is the bar of both. ``closeEvent`` waits for them and ``_release_background_threads`` releases
them. 0.8.62: the confirmed groups a Pause left are kept on disk (``ui/durable_job``), so the
removal stays paused after a restart; Continue asks again and moves nothing until the person
confirms.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import uuid4

from PySide6.QtCore import QThread, QTimer, Slot
from PySide6.QtWidgets import QWidget
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.companion_files import path_present
from beatneat.application.duplicate_recycle import RemovalDestination
from beatneat.application.duplicate_service import (
    DuplicateAnalysisService,
    DuplicateCandidateMember,
    LookAlikeScope,
    group_key,
)
from beatneat.application.exact_duplicate_service import (
    ExactDuplicateAnalysis,
    ExactDuplicateAnalysisService,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.job_checkpoints import JobCheckpoint
from beatneat.application.job_progress import ScopeProgress
from beatneat.application.look_alikes import (
    GROUP_COPIES,
    ChosenGroup,
    LookAlike,
    LookAlikeCheck,
    chosen,
    for_one_question,
    look_alike,
    same_copies,
)
from beatneat.application.removal_playlists import PlaylistRemovalChoice
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEventStore,
    DuplicateRecoveryEventType,
    DuplicateRecoveryKind,
)
from beatneat.db.plex_facts import PlexFact
from beatneat.db.ui_state_repository import ToolAuditRepository
from beatneat.db.workflow_activity_repository import usual_seconds
from beatneat.ui import look_alikes_answer as answer
from beatneat.ui import review_messages as msg
from beatneat.ui import thread_lifetime
from beatneat.ui.action_availability import ReadOnlyReason, waits_for
from beatneat.ui.audio_progress import run_line
from beatneat.ui.background_workers import (
    ExactDuplicateWorker,
    FilePreflightWorker,
    ScanCancellationToken,
)
from beatneat.ui.duplicate_refusals import refusal_text
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.job_choices import cancel_after_asking, guard_start
from beatneat.ui.library_delete_controller import NotRestored, not_back_words
from beatneat.ui.named_files import folder_is_gone
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.shell_wiring import job_seconds
from beatneat.ui.window_jobs import JobController, JobControls, WindowJob
from beatneat.ui.window_text import format_duration, safe_status_error
from beatneat.ui.write_access_question import SameClick
from beatneat.ui.write_confirmation import confirm_write

if TYPE_CHECKING:
    from beatneat.application.duplicate_service import LookAlikeCoverage
    from beatneat.ui.look_alikes_page import LookAlikesPage, RunState, ScopeKey
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.tool_status_line import Tone
    from beatneat.ui.write_access_question import ReadOnlyReason


def _saved_groups(details: Mapping[str, Any]) -> tuple[ChosenGroup, ...]:
    """0.8.62: the groups that a paused removal kept, in order (none when one can't be read)."""

    try:
        return tuple(ChosenGroup.from_document(item) for item in details.get("groups") or ())
    except (KeyError, TypeError, ValueError):
        return ()


@dataclass(frozen=True, slots=True)
class NotMoved:
    """A group that a removal could not finish: the file, why it stayed, and whether it may have
    moved in spite of the error."""

    key: str
    path: Path
    why: str
    unsure: bool = False


@dataclass(frozen=True, slots=True)
class Removed:
    """What a removal did."""

    # Each copy that moved, with the operation that Undo takes back ("": the Recycle Bin has it).
    moved: Mapping[Path, str]
    # The files beside them that went along, by operation, and how many could not.
    beside: Mapping[str, Path] = field(default_factory=dict)
    beside_stayed: int = 0
    not_moved: tuple[NotMoved, ...] = ()
    # 0.8.22: a Pause or a Cancel ended it between groups; these groups were not started.
    left: tuple[ChosenGroup, ...] = ()
    # An error that belongs to no file ended it.
    ended: str = ""


@dataclass(slots=True)
class _CheckRun:
    """The check that runs, or waits after a Pause."""

    check: LookAlikeCheck
    # The controller's count of writes when it began: a Continue after a write starts over.
    writes: int
    # A change after this moment makes the saved result old.
    began: datetime
    # The one track it is about, when Library opened the tool for it.
    track: Path | None = None
    stop: Literal["", "pause", "cancel"] = ""
    held: bool = False
    # The groups with a choice that this check found with the same copies.
    same: dict[str, LookAlike] = field(default_factory=dict)
    # 0.9.10: the chosen folder, when it has no track and isn't there.
    nowhere: str = ""
    progress: ScopeProgress = field(default_factory=ScopeProgress)


@dataclass(slots=True)
class _PlanRun:
    """A removal from its click to the answer to its question."""

    groups: tuple[ChosenGroup, ...]
    # The marked groups that wait for the next removal.
    waiting: int = 0
    # After Continue: the groups that a Pause left.
    carried: bool = False
    # What happens with the playlist files, once that was asked.
    choice: PlaylistRemovalChoice | None = None
    # How many groups this removal left out because they changed, and because of something else.
    changed: int = 0
    held: int = 0


# What the journal names for a removal that never started.
_SOURCE = "Auto Deduplicate marked copies"


# A larger selection that only changed its order asks for a new check.
_SELECTION_ORDER = 20_000


def _unchanged(
    decided: Mapping[str, LookAlike], found: Iterable[LookAlike]
) -> dict[str, LookAlike]:
    """The groups with a choice that a check found with the same copies."""

    same: dict[str, LookAlike] = {}
    for each in found:
        before = decided.get(each.key)
        if before is not None:
            pause_for_gui()
            if same_copies(before, each):
                same[each.key] = before
    return same


def _may_have_moved(path: Path) -> bool:
    """After an error: whether the file is gone from its place, or its place can't be read."""

    try:
        return not path_present(path)
    except OSError:
        return True


def _choice(run: _PlanRun) -> dict[str, Any]:
    return {} if run.choice is None else {"playlist_removal_choice": run.choice}


def _left_notes(reasons: Mapping[str, str]) -> dict[str, str]:
    """Each left-out group with its reason, for its line on the page."""

    return {key: msg.LOOK_ALIKES_LEFT_NOTE(why=why) for key, why in reasons.items()}


def _why(each: NotMoved) -> str:
    if each.unsure:
        return msg.LOOK_ALIKES_UNSURE(name=str(each.path))
    return msg.LOOK_ALIKES_NOT_MOVED(detail=each.why)


def _removed(
    result: Mapping[str, Any], planned: Mapping[str, str], groups: Sequence[ChosenGroup]
) -> Removed:
    """The removal's result for the page. ``planned``: the page's group of each group."""

    moved: dict[Path, str] = {}
    not_moved: list[NotMoved] = []
    waiting: set[str] = set()
    first = {group.key: group.goes[0].path for group in groups}
    for outcome in result["groups"]:
        key = planned.get(str(outcome["group_id"]), "")
        for entry in outcome["removed"]:
            managed = entry["destination"] == "managed_recovery"
            moved[Path(entry["path"])] = str(entry["operation_id"]) if managed else ""
        for entry in outcome["failed"]:
            path = Path(entry["path"])
            why = safe_status_error(refusal_text(str(entry.get("message") or "")))
            not_moved.append(NotMoved(key, path, why, unsure=_may_have_moved(path)))
        if outcome["status"] == "not_started":
            waiting.add(key)
        elif not outcome["removed"] and not outcome["failed"] and key in first:
            not_moved.append(NotMoved(key, first[key], msg.LOOK_ALIKES_CARRY_FAILED()))
    return Removed(
        moved,
        beside={
            str(entry["operation_id"]): Path(entry["path"])
            for entry in result.get("companion_completed") or ()
        },
        beside_stayed=len(result.get("companion_failed") or ()),
        not_moved=tuple(not_moved),
        left=tuple(group for group in groups if group.key in waiting),
    )


class LookAlikesController(JobController):
    """Builds Duplicates, and answers the page of Fingerprint look-alikes."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        from beatneat.db.engine import database_path_of
        from beatneat.ui.duplicate_preferences import KeeperPreferences

        self._keepers = KeeperPreferences(database_path_of(window._session_factory))
        self._copies_restored_before_open = False
        # The page, once the tool was opened.
        self.page: LookAlikesPage | None = None
        self._closed = False
        self._coverage_revision: int | None = None
        # 0.8.22: the jobs on the job base. 0.8.62: the byte check stays one step: it reads
        # one group's files once. Measured: the largest group of a large library (two
        # copies, 231 MB) in 0.19 s from a local disk (about 2 s over a 1 Gb network share),
        # a group of 141 copies in 0.78 s; a 300,000-track sandbox holds only pairs.
        self.exact_job: WindowJob[ExactDuplicateWorker] = WindowJob(
            "exact_duplicate",
            closing_status="Cancelling byte verification before exit...",
            label="Comparing duplicate files byte for byte",
            controls=JobControls(
                stop=True,
                pause_note=(
                    "Checking one group's bytes reads its files once and takes a few seconds "
                    "(the largest groups measured: under a second from a local disk, about 2 s "
                    "over a network), so it can't hold part-way; Cancel ends it and nothing is "
                    "changed."
                ),
                stop_note="End the byte check at the next chunk; nothing is changed.",
                continue_note="Check the bytes again from Duplicates to compare the group.",
            ),
        )
        self.dedupe_job: WindowJob[FilePreflightWorker] = WindowJob(
            "auto_deduplicate",
            closing_status="Waiting for Auto Deduplicate before exit...",
            label="Removing duplicate copies",
            unit="groups",
            controls=JobControls(
                pause=True,
                stop=True,
                continue_after_stop=True,
                pause_note=(
                    "Pause after the current group; each group's removals are complete, and the "
                    "groups not started are kept, also when you close BeatNeat. Continue "
                    "shows them again and asks you to confirm them."
                ),
                stop_note=(
                    "End after the current group and forget the groups not started; the copies "
                    "already moved stay moved, and Restore brings them back. It asks first."
                ),
                continue_note=(
                    "Show the groups not started and confirm them, then remove them. Declining "
                    "keeps Auto Deduplicate paused."
                ),
                writes_files=True,
            ),
            on_discard=self._discard_auto_deduplicate,
        )
        # 0.8.62: the confirmed groups a Pause left are kept on disk (``ui/durable_job``), so
        # Continue works after a restart; it previews them and asks again.
        self.dedupe_durable = DurableJob(
            self.dedupe_job, checkpoint_store(window), start_rest=self._continue_saved_dedupe
        )
        # The removal that runs or ran last.
        self._removal = _PlanRun(())
        self.dedupe_durable.restore()
        self._carried = False
        # What Undo puts back: each removal's operation and the file's place, and which of them
        # are files that lay beside a copy.
        self._undoable: dict[str, Path] = {}
        self._beside: set[str] = set()
        self._put_back: list[Path] = []
        # The track whose copies the page shows, when Library opened it.
        self._track: Path | None = None
        self._named: tuple[Path, ...] = ()
        # The selected tracks that the shown check was about.
        self._checked_paths: tuple[Path, ...] = ()
        self._writes = 0
        self._check_run: _CheckRun | None = None
        self._plan_run: _PlanRun | None = None
        self._again: set[str] = set()
        # 0.8.33: the desktop application reads off the GUI thread. The newest request wins.
        self._checks = TaskRunner(window)
        self._checks.succeeded.connect(self._on_checked)
        self._checks.failed.connect(self._on_check_failed)
        self._checks.progress.connect(lambda *_counts: self.refresh_page())
        self._plans = TaskRunner(window)
        self._plans.succeeded.connect(self._on_planned)
        self._plans.failed.connect(self._on_plan_failed)
        self._reads = TaskRunner(window)
        self._reads.succeeded.connect(self._on_read_again)
        self._reads.failed.connect(self._on_read_again_failed)
        self._facts = TaskRunner(window, asked=False)
        self._facts.succeeded.connect(self._on_copy_facts)
        self._facts_request = 0
        self._copies_coverage = TaskRunner(window, asked=False)
        # How long a fingerprint took in earlier runs, read by the count (0.9.13).
        self._paces: dict[str, float | None] = {}
        self._copies_coverage.succeeded.connect(self._copies_counted)
        self._copies_coverage.failed.connect(self._waiting_failed)
        self._coverage = TaskRunner(window, asked=False)
        self._coverage.succeeded.connect(self._on_coverage)
        self._coverage.failed.connect(self._coverage_failed)
        self._waiting = TaskRunner(window, asked=False)
        self._waiting.succeeded.connect(self._make_fingerprints)
        self._waiting.failed.connect(self._waiting_failed)

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.exact_job, self.dedupe_job)

    def shutdown(self) -> None:
        """The window closes: a check ends, and a removal that is still planned asks nothing. A
        paused removal stays on disk for Continue."""

        self._closed = True
        if self._check_run is not None:
            self._check_run.stop = "cancel"
        self._check_run = self._plan_run = None
        for runner in (
            self._checks,
            self._plans,
            self._reads,
            self._facts,
            self._coverage,
            self._copies_coverage,
            self._waiting,
        ):
            runner.discard()

    # The Duplicates workspace ------------------------------------------------------------------

    def build_duplicates_page(self) -> QWidget:
        # 0.8.64: the page's modules load when it is first opened, not at start-up.
        from beatneat.ui.duplicates_controller import DuplicatesController, DuplicatesHooks
        from beatneat.ui.duplicates_workspace import DuplicatesCallbacks, DuplicatesWorkspace

        workspace = DuplicatesWorkspace(
            self._window._session_factory,
            DuplicatesCallbacks(stop_playback=self._window._stop_playback),
            # 0.8.35 (part QA): built in its place (see LazyPages.ensure).
            parent=self._window.workspace_stack,
        )
        workspace.documentation_requested.connect(
            self._window.navigation_controller.show_documentation
        )
        self._window.duplicates_workspace = workspace
        workspace.comparison.set_compact_threshold(
            self._window._user_settings.duplicate_copies_compact_threshold
        )
        workspace.look_alikes_requested.connect(self._show_alike_part)
        workspace.print_button.clicked.connect(self._copies_waiting)
        workspace.past_removals_requested.connect(self._show_past_removals_tab)
        # 0.8.61: the files left out because they hold a video track, in Library.
        workspace.video_tracks_requested.connect(
            lambda: self._window.library_page.show_video_tracks()
        )
        # 0.8.10: the groups of copies and their comparison (ui/duplicates_controller.py).
        self._window.duplicates_controller = DuplicatesController(
            workspace,
            DuplicatesHooks(
                service_factory=self._window._create_ui_automation_service,
                confirm=lambda spec: confirm_write(self._window, spec),
                announce=lambda title, detail="", undo=None, view=None, view_label="": (
                    self._window.shell.announce(
                        title,
                        detail,
                        view=view or self._window.shell.view_workspace(Workspace.DUPLICATES),
                        view_label=view_label if view else msg.HOME_VIEW(),
                        undo=undo,
                    )
                ),
                after_write=self._after_duplicate_copies_write,
                restore_copies=self._restore_copies,
                open_settings=lambda: self._window._open_documented_setting(
                    "library", "duplicateCopiesLocationPriorityEdit"
                ),
                play=self._play_duplicate_copy,
                format_duration=lambda seconds: format_duration(
                    seconds, self._window._user_settings.duration_display
                ),
                write_refusal=self._duplicate_write_refusal,
                read_only_hint=self._window.writer_lease_controller.read_only_change_reason,
                open_tool=self._open_duplicate_tool,
                ensure_removal_location=self._window.backup_controls.ensure_removal_location,
                open_formats=lambda: self._window._open_documented_setting(
                    "library", "duplicateCopiesFormatClassComboBox"
                ),
                keepers=self._keepers,
                undo_removal=self._undo_removal,
                persistent_compare=self._window._cache_dir is not None,
                play_samples=self._play_duplicate_samples,
                collect_steps=lambda: self._window._user_settings.duplicate_copies_collect_steps,
                remember_exclusions=lambda: (
                    self._window._user_settings.duplicate_copies_remember_exclusions
                ),
                offer_album_override=lambda: (
                    self._window._user_settings.duplicate_copies_offer_album_override
                ),
                switch_copy=self._switch_duplicate_copy,
                pilot_groups=lambda: (
                    self._window._user_settings.duplicate_copies_pattern_pilot_groups
                ),
                # 0.8.59: Step through's K follows Review's K key setting.
                review_k_key=lambda: self._window._user_settings.review_k_key,
                plex_in_use=lambda: self._window._user_settings.plex_enabled,
                read_plex_facts=self._read_duplicate_plex_facts,
            ),
            self._window,
        )
        # The rail counts the groups of copies Duplicates lists, nothing before its first read
        # (the fingerprint look-alikes and Home's read no longer set it).
        self._window.duplicates_controller.groups_counted.connect(self._count_missing)
        self._window.duplicates_controller.groups_counted.connect(
            lambda count: workspace.set_tab_count(0, count)
        )
        self._window.duplicates_controller.groups_counted.connect(
            self._window.tools_wiring.update_duplicate_group_count
        )
        if self._copies_restored_before_open:
            self._copies_restored_before_open = False
            self._window.duplicates_controller.refresh_after_copies_changed()
        return workspace

    def _read_duplicate_plex_facts(
        self,
        comparison_id: str,
        progress: Callable[[int, int, str], None],
        token: ScanCancellationToken,
        resume_id: str | None,
    ) -> Mapping[str, Any]:
        from beatneat.db.engine import database_path_of

        window = self._window
        if window._safe_mode:
            raise ValueError("Safe Mode does not connect to Plex.")
        if window.database_writer_state == "ready":
            return window._create_ui_automation_service().refresh_duplicate_plex_facts(
                comparison_id,
                progress=progress,
                is_cancelled=lambda: not token.wait_for_permission(),
            )

        # Reuse the verified local writer transport. A read-only window never starts a local
        # refresh on a connection it cannot prove is the database's writer.
        holder_provider = getattr(window.writer_lease_controller, "tool_server_holder", None)
        holder = holder_provider() if callable(holder_provider) else None
        database = database_path_of(window._session_factory)
        if holder is None or database is None:
            raise ValueError("A verified local background server is required for this read.")
        transport = import_module("beatneat.automation.desktop_server")
        server = transport.DesktopServer.connect(database, holder, window._user_settings)

        def control() -> str | None:
            # 0.8.61: a Pause keeps the run paused on the server (Continue resumes it); only a
            # Cancel cancels it and discards its saved position.
            job = getattr(getattr(window, "duplicates_controller", None), "plex_facts_job", None)
            if token.is_cancelled() or token.should_stop_after_current():
                return "cancel" if getattr(job, "cancel_requested", False) else "pause"
            return "pause" if token.is_pause_requested() else None

        result: dict[str, Any] = server.run_operation(
            "library.duplicates.plex_facts.refresh",
            {"comparison_id": comparison_id},
            progress=progress,
            control=control,
            resume_id=resume_id,
        )
        if result.get("cancelled"):
            paused_id = result.get("desktop_paused_run_id")
            return {"run_id": paused_id, "paused": bool(paused_id), "stopped": True}
        return result

    def _undo_removal(self, available: dict[str, str]) -> None:
        restore = self._window.library_delete_controller
        restore.remember_restorable(available, available)
        restore.undo_library_removal(tuple(available), duplicate_copies=True)

    def _show_past_removals_tab(self) -> None:
        window = self._window
        workspace = window.duplicates_workspace
        window.shell.show_past_removals_tab(workspace)

    def _after_duplicate_copies_write(self) -> None:
        self._window.inventory_model.reload()
        self.library_changed()
        self._window.tools_wiring.refresh_duplicates_menu()
        self._window.job_surface_controller.refresh_job_drawer()

    def _duplicate_write_refusal(
        self,
        action: str = "remove copies",
        *,
        ask: bool,
        retry: Callable[[], None] | None = None,
    ) -> str | None:
        """Why a duplicate write may not start now (None: it may). 0.9.7 (owner ruling): at a
        click (``ask``) a read-only refusal also asks whether to switch this window to writing
        (``retry``: what starts again once it writes); a check that only reads the reason
        passes ``ask=False``. A duplicate write runs only in this window (never on the
        automation server), so it asks while the server writes too."""

        if self._window._safe_mode:
            return "Safe Mode does not permit media-file changes."
        if blocking := self._window._blocking_job_key(ignore_identification=True):
            return waits_for(blocking)
        refused: list[str] = []
        self._window.writer_lease_controller.change_refused(
            refused.append, action=action, ask=ask, retry=retry
        )
        reason = next(iter(refused), None)
        if reason is not None and self._window.database_writer_state == "read_only":
            return ReadOnlyReason(reason, action)
        return reason

    def refresh_duplicate_write_access(self) -> None:
        """Who writes changed, or a job ended: Duplicates takes back what it refused before.
        Never while this window is read-only: asking would take a free role without a click."""

        duplicates = getattr(self._window, "duplicates_controller", None)
        if duplicates is not None and self._window.database_writer_state == "ready":
            duplicates.refresh_write_access()

    def _open_duplicate_tool(self, key: str) -> None:
        if key in {"broken_albums", "repair_playlists"}:
            from beatneat.ui.duplicate_maintenance_dialog import DuplicateMaintenanceDialog

            DuplicateMaintenanceDialog(
                self._window,
                repair_playlists=key == "repair_playlists",
                write_refusal=self._duplicate_write_refusal,
            ).open()
        elif key == "past_removals":
            # 0.8.36 part DQ: the re-audit's swap proposals for review.
            self._window.shell.open_duplicate_swaps()

    # Listening ---------------------------------------------------------------------------------

    def _play_duplicate_copy(self, path: Path) -> None:
        self._started_playing(path)
        self._window._desktop_playback().play(path)

    def _play_duplicate_samples(self, paths: Sequence[Path]) -> None:
        self._started_playing(None)
        self._window._desktop_playback().play_samples(paths)

    def _switch_duplicate_copy(self, path: Path, members: Sequence[Path]) -> None:
        self._started_playing(path)
        self._window._desktop_playback().switch_copy(path, members)

    def _started_playing(self, path: Path | None) -> None:
        self._window._playback_surface = "duplicates"
        if self.page is not None:
            self.page.set_playing(path)

    def _play_or_stop(self, path: Path) -> None:
        if self.page is not None and self.page.playing == path:
            self._window._stop_playback()
        else:
            self._play_duplicate_copy(path)

    def show_playback(self, message: str, active: bool) -> None:
        """The player's words, for a copy played here or in Duplicates. Another page's track
        says nothing here."""

        if self.page is not None:
            here = getattr(self._window, "_playback_surface", "library") == "duplicates"
            self.page.show_playback(message if here else "", active and here)

    # The tool ----------------------------------------------------------------------------------

    def _tool_page(self) -> LookAlikesPage:
        if self.page is None:
            from beatneat.ui.look_alikes_page import LookAlikesPage

            window = self._window
            page = self.page = LookAlikesPage(
                window._session_factory,
                # The removal is a job of its own (``dedupe_job``): closing the window, the job
                # strip and a hand-over of the writing role already wait for it and name it.
                writing=lambda: False,
                running=self._busy,
                duration=lambda seconds: format_duration(
                    seconds, window._user_settings.duration_display
                ),
                k_is_previous=lambda: window._user_settings.review_k_key == "previous",
            )
            page.write_blocker = self._write_blocker
            page.group.menu_hook = window.track_menu_controller.attach_look_alike_copy
            page.shown.connect(self._follow_selection)
            page.scope_chosen.connect(self._read_coverage)
            page.fingerprint_missing.clicked.connect(self._find_waiting)
            page.duplicates_requested.connect(
                lambda: window.navigation_controller.switch_duplicate_part(Workspace.DUPLICATES)
            )
            page.check_asked.connect(self.check)
            page.remove_asked.connect(self.remove_marked)
            page.undo_asked.connect(self.undo_last_duplicate_recovery)
            page.bytes_asked.connect(self.check_bytes)
            page.group.copies_shown.connect(self._read_copy_facts)
            page.play_asked.connect(self._play_or_stop)
            page.switch_asked.connect(self._switch_duplicate_copy)
            line = page.run_line
            line.pause_button.clicked.connect(lambda: self._pause_run())
            line.continue_button.clicked.connect(lambda: self._continue_run())
            line.cancel_button.clicked.connect(lambda: self._cancel_run())
            # The jobs' page, for Home, the job strip and Tools.
            self.exact_job.bar = self.dedupe_job.bar = line
        return self.page

    def _write_blocker(self, action: str, retry: Callable[[], None]) -> str | None:
        """A duplicate write runs only in this window, never on the automation server, so the
        question to switch comes up while the server writes too."""

        lease = self._window.writer_lease_controller
        reason = lease.unrouted_tool_reason(action)
        if reason is not None and hasattr(reason, "ask"):
            cast("ReadOnlyReason", reason).ask = partial(lease.ask_to_write, action, retry=retry)
        return reason

    @Slot()
    def _show_alike_part(self) -> None:
        """Return to the same comparison, including an explicit list or a single track."""
        window = self._window
        page = self.page
        if page is None:
            self.open_tool()
            return
        tools = window.tools_workspace
        tools.show_tool_form(page, window.tools_wiring.tool_origin())
        page.resume_part(
            lambda: window.navigation_controller.switch_duplicate_part(Workspace.TOOLS)
        )
        if self._coverage_revision != window.inventory_model.inventory_revision:
            self._read_coverage()

    def open_tool(
        self, source: DuplicateCandidateMember | None = None, *, named: tuple[Path, ...] = ()
    ) -> None:
        """Show the tool, or the copies of one track (``source``, from Library)."""

        page = self._tool_page()
        removing = page.run.kind in {"plan", "remove"} and not page.run.paused
        if named and (page.run.kind or self._plan_run is not None):
            self._say(msg.LOOK_ALIKES_RUNNING(), "danger")
            return
        if not removing:
            if named != self._named:
                page.forget_results()
            self._named = named
            self._track = None if source is None else source.path
            if self._check_run is not None and self._check_run.track != self._track:
                # Its answer would stand under another scope.
                self._check_run.stop = "cancel"
                self._check_run = None
            page.show_track("" if source is None else source.path.name)
        self._window.tools_wiring.show_tool_form(page)
        self._follow_selection()
        changed_to_named = bool(named) and page.scope_value != "selected"
        if named:
            page.cards.set_value("selected")
        self.refresh_page()
        if source is None:
            if not changed_to_named:
                self._read_coverage()
        elif removing:
            self._say(msg.LOOK_ALIKES_RUNNING(), "danger")
        else:
            self.check()

    def review_track_look_alikes(self, source: DuplicateCandidateMember) -> None:
        self.open_tool(source)

    def _service(self) -> DuplicateAnalysisService:
        return DuplicateAnalysisService.for_settings(
            self._window._session_factory, self._window._user_settings
        )

    def _read(
        self, runner: TaskRunner, phase: str, work: Callable[[Callable[..., None]], object]
    ) -> None:
        """Run ``work`` off the GUI thread, in place of what ``runner`` still reads. Tests and
        embedders read small scopes at once."""

        if self._window._defer_startup_work or self._window.inventory_model.total_rows > 500:

            def start() -> None:
                runner.start(phase, work)

            runner.replace_when_idle(start)
            return
        try:
            result = work(lambda done, total, text: runner.progress.emit(phase, done, total, text))
        except Exception as exc:
            runner.failed.emit(phase, str(exc) or type(exc).__name__)
        else:
            runner.succeeded.emit(phase, result)

    @Slot()
    def _follow_selection(self) -> None:
        """The page is shown again: other tracks may be selected in Library by now."""

        if (page := self.page) is None:
            return
        selection = self._window.library_actions_controller
        changed = page.checked_selection and not self._still_selected(
            self._named or selection.selected_inventory_paths()
        )
        page.set_selected(
            len(self._named) or selection.inventory_selection_count(), changed=changed
        )
        page.refresh()

    def _still_selected(self, paths: tuple[Path, ...]) -> bool:
        before = self._checked_paths
        if paths == before or len(paths) != len(before):
            return paths == before
        # The same tracks in another order; a very large selection is not sorted for it.
        return len(paths) <= _SELECTION_ORDER and set(paths) == set(before)

    @Slot()
    def _read_coverage(self) -> None:
        """What a check of the chosen scope can compare. A folder's is known after its check."""

        page = self._tool_page()
        key = page.scope_key()
        self._coverage_revision = self._window.inventory_model.inventory_revision
        if key[0] == "folder" or self._track is not None or page.answered:
            self._coverage.discard()
            page.counting_coverage(False)
            return
        page.counting_coverage(True)
        service, scope = self._service(), self._scope()
        self._read(
            self._coverage, "coverage", lambda _step: (key, service.fingerprint_coverage(scope))
        )

    @Slot(str, object)
    def _on_coverage(self, _phase: str, result: object) -> None:
        if self._closed or self.page is None:
            return
        key, coverage = cast("tuple[ScopeKey, LookAlikeCoverage]", result)
        if self.page.scope_key() == key and not self.page.answered and self._track is None:
            self.page.show_coverage(key, coverage)

    def _coverage_failed(self, _phase: str, _detail: str) -> None:
        if not self._closed and self.page is not None:
            self._coverage_revision = None
            self.page.counting_coverage(False)

    def _count_missing(self, _count: int = 0) -> None:
        if self._closed:
            return
        self._window.duplicates_workspace.set_missing_prints(None, None)
        service, factory, paces = self._service(), self._window._session_factory, self._paces

        def count(_step: Callable[..., None]) -> object:
            paces.update(usual_seconds(factory, "fingerprint"))
            return service.fingerprint_coverage()

        self._read(self._copies_coverage, "copies", count)

    def _copies_counted(self, _phase: str, result: object) -> None:
        if self._closed:
            return
        waiting = cast("LookAlikeCoverage", result).gaps.get("waiting", 0)
        self._window.duplicates_workspace.set_missing_prints(
            waiting,
            self._paces.get("fingerprint") if waiting else None,
        )

    def _copies_waiting(self) -> None:
        if self._waiting.busy or self._busy() or self._window._reject_start_while_busy():
            return
        service, writes = self._service(), self._writes
        self._window.duplicates_workspace.print_note.setText(msg.DUP_MISSING_WAIT())
        self._read(
            self._waiting,
            "copies",
            lambda _step: (None, writes, service.waiting_fingerprints(None)),
        )

    def _find_waiting(self) -> None:
        page = self._tool_page()
        if self._waiting.busy or self._busy() or self._window._reject_start_while_busy():
            return
        service, scope, writes = self._service(), self._scope(), self._writes
        page.outcome.show_outcome(msg.DUP_MISSING_WAIT())
        self._read(
            self._waiting,
            "missing",
            lambda _step: (scope, writes, service.waiting_fingerprints(scope)),
        )

    def _waiting_failed(self, phase: str, detail: str) -> None:
        if self._closed:
            return
        if phase == "copies":
            self._window.duplicates_workspace.set_missing_prints(0, None)
            self._window.duplicates_workspace.set_status(msg.DUP_MISSING_FAILED())
        elif self.page is not None:
            self.page.outcome.show_outcome(msg.DUP_MISSING_FAILED(), "danger")

    def _make_fingerprints(self, phase: str, result: object) -> None:
        copies = phase == "copies"
        if self.page is None and not copies:
            return
        window = self._window
        scope, writes, paths = cast(tuple[LookAlikeScope | None, int, tuple[Path, ...]], result)
        if (
            not paths
            or (not copies and (scope != self._scope() or self._track))
            or writes != self._writes
            or self._busy()
        ):
            if copies:
                window.duplicates_workspace.set_status(msg.DUP_MISSING_CHANGED())
                self._count_missing()
            elif self.page is not None:
                self.page.outcome.show_outcome(msg.DUP_MISSING_CHANGED())
                self._read_coverage()
            return
        if copies:
            self._count_missing()
        elif self.page is not None:
            self.page.outcome.show_outcome("")
        controller = window.fingerprint_controller
        if window._reject_start_while_busy() or not guard_start(window, controller.job):
            return
        if window.track_menu_controller.run_selected_on_server(
            "library.fingerprint",
            paths,
            action=msg.DUP_MISSING_ACTION(),
            retry=SameClick(
                self._copies_waiting if copies else self._find_waiting,
                (lambda: None) if copies else self._scope,
                msg.DUP_MISSING_RETRY(),
            ),
        ):
            return
        window._automatic_fingerprint_cycle = False
        controller.start_fingerprinting_paths(paths, automatic=False)

    # Check -------------------------------------------------------------------------------------

    def _scope(self) -> LookAlikeScope | None:
        """What the page's scope covers (None: every track)."""

        page = self._tool_page()
        if self._track is not None:
            return LookAlikeScope(paths=(self._track,))
        if page.scope_value == "selected":
            selection = self._window.library_actions_controller
            return LookAlikeScope(paths=self._named or selection.selected_inventory_paths())
        if page.scope_value == "folder":
            return LookAlikeScope(folder=Path(page.folder))
        return None

    @Slot()
    def check(self) -> None:
        """Read the groups of the chosen scope. A check that still runs gives way to it."""

        if self._check_run is not None:
            self._check_run.stop = "cancel"
        page = self._tool_page()
        page.check_started()
        page.outcome.show_outcome("")
        settings = self._window._user_settings
        self._check_run = _CheckRun(
            LookAlikeCheck(self._service(), settings, self._scope()),
            self._writes,
            datetime.now(UTC),
            self._track,
        )
        self._check_run.progress.start(None)
        self._read_check(self._check_run)

    def _read_check(self, run: _CheckRun) -> None:
        decided = self._tool_page().model.decided()

        def read(step: Callable[[int, int, str], object]) -> LookAlikeCheck:
            with long_lived_build():
                check = run.check.read(
                    lambda done, total: step(done, total, ""), lambda: bool(run.stop)
                )
                run.same = _unchanged(decided, check.found)
            folder = None if check.scope is None else check.scope.folder
            if folder and not check.coverage.tracks and folder_is_gone(str(folder)):
                run.nowhere = str(folder)
            self._save_result(run)
            return check

        self._read(self._checks, "check", read)
        self.refresh_page()

    def _save_result(self, run: _CheckRun) -> None:
        """The Tools list shows the last check of every track. A check of a part, or one that did
        not reach its end, leaves that result alone, and a read-only window saves nothing."""

        window, check = self._window, run.check
        if run.stop or not check.finished or check.scope is not None:
            return
        if window._safe_mode or window.database_writer_state != "ready":
            return
        record = answer.saved_result(check.covered(run.began), len(check.found))
        try:
            with window._session_factory.begin() as session:
                # Tools and check-ups share one document: lock before reading its other results.
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                ToolAuditRepository(session).save("look_alikes", record)
        except (SQLAlchemyError, ValueError):
            return  # the page shows the check all the same

    @Slot(str, object)
    def _on_checked(self, _phase: str, result: object) -> None:
        run, page = self._check_run, self.page
        if run is None or page is None or result is not run.check:
            return
        check = run.check
        if run.stop == "pause" and not check.finished:
            run.held = True
            run.progress.pause()
            self.refresh_page()
            return
        self._check_run = None
        if run.nowhere:
            text = msg.TOOL_ANSWERS_NO_FOLDER_AT(folder=run.nowhere)
            self._check_ended_without_a_list(text, "danger")
            self.refresh_page()
            return
        # A cancelled check shows what it found, unless an earlier check is shown.
        if check.finished or (check.place and not page.checked):
            if run.track is None and check.scope is not None:
                self._checked_paths = check.scope.paths
            page.removable_paths = (
                frozenset(self._checked_paths)
                if run.track is None and check.scope is not None and check.scope.paths
                else None
            )
            page.show_checked(check.found, check.covered(datetime.now(UTC)), run.same)
            if check.scope is None and check.finished:
                tools = getattr(self._window, "tools_workspace", None)  # built when first opened
                if tools is not None:
                    tools.refresh_states()
            if run.writes != self._writes:
                page.set_stale()
        else:
            self._check_ended_without_a_list(msg.LOOK_ALIKES_CHECK_CANCELLED())
        self.refresh_page()

    def _check_ended_without_a_list(self, text: str, tone: Tone = "neutral") -> None:
        page = self._tool_page()
        self._say(f"{text} {msg.LOOK_ALIKES_EARLIER()}" if page.checked else text, tone)
        page.check_stopped()

    @Slot(str, str)
    def _on_check_failed(self, _phase: str, message: str) -> None:
        if self._check_run is None:
            return
        self._check_run = None
        self._check_ended_without_a_list(
            msg.LOOK_ALIKES_FAILED(detail=safe_status_error(message)), "danger"
        )
        self.refresh_page()

    @Slot()
    def library_changed(self) -> None:
        """Files or records changed after the check: the page says so. A removal reads its groups
        again anyway, so nothing that changed is ever moved."""

        self._writes += 1
        self._coverage_revision = None
        if self.page is not None:
            self.page.set_stale()

    # What runs ---------------------------------------------------------------------------------

    def _busy(self) -> bool:
        run = self._check_run
        return (
            self._plan_run is not None
            or (run is not None and not run.held)
            or self.exact_job.active()
            or self.dedupe_job.active()
        )

    def _run_state(self) -> RunState:
        from beatneat.ui.look_alikes_page import RunState

        job = self.dedupe_job
        if self._plan_run is not None:
            return RunState(
                "plan",
                msg.LOOK_ALIKES_PLANNING(),
                can_cancel=True,
                cancel_tip=msg.LOOK_ALIKES_PLAN_CANCEL_TIP(),
            )
        if self.exact_job.active():
            return RunState(
                "bytes",
                msg.LOOK_ALIKES_BYTES_RUN(),
                can_cancel=self.exact_job.can_cancel(),
                cancel_tip=self.exact_job.controls.cancel_tooltip(),
            )
        if job.active() or not self._check_run:
            paused = not job.active() and job.can_continue()
            if job.active() or paused:
                return RunState(
                    "remove",
                    job.label,
                    line=job.line(),
                    done=job.progress.done,
                    total=job.progress.total,
                    paused=paused,
                    can_pause=job.can_pause(),
                    can_continue=job.can_continue(),
                    can_cancel=job.can_cancel(),
                    pause_tip=job.controls.pause_tooltip(),
                    continue_tip=job.controls.continue_tooltip(),
                    cancel_tip=job.controls.cancel_tooltip(),
                )
            return RunState()
        run = self._check_run
        check = run.check
        total = None if check.ids is None else len(check.ids)
        if total and (check.place != run.progress.done or total != run.progress.total):
            if not run.progress.started:
                run.progress.start(total)
            run.progress.advance(check.place, total)
        return RunState(
            "check",
            msg.LOOK_ALIKES_CHECKING(),
            line=""
            if total is None
            else run_line(
                check.place,
                total,
                unit=msg.DUP_JOBS_GROUPS(),
                eta_seconds=run.progress.eta_seconds(),
                running=not run.held,
            ),
            done=check.place,
            total=total,
            paused=run.held,
            can_pause=not run.stop,
            can_continue=run.held,
            can_cancel=run.held or run.stop != "cancel",
            pause_tip=msg.TOOL_PAGE_PAUSE_TIP(),
            continue_tip=msg.TOOL_PAGE_CONTINUE_TIP(),
            cancel_tip=msg.LOOK_ALIKES_CHECK_CANCEL_TIP(),
        )

    @Slot()
    def refresh_page(self) -> None:
        """The page's run line, and whether copies can be removed now. The job strip's timer
        calls it while a job runs."""

        if self.page is not None:
            self.page.set_blocked(self._removal_blocked_reason())
            self.page.show_run(self._run_state())

    def _pause_run(self) -> None:
        kind = self._run_state().kind
        if kind == "remove":
            self.dedupe_job.pause()
        elif kind == "check" and self._check_run is not None:
            self._check_run.stop = "pause"
        self.refresh_page()

    def _continue_run(self) -> None:
        kind, run = self._run_state().kind, self._check_run
        if kind == "remove":
            self.dedupe_job.continue_()
        elif kind == "check" and run is not None and run.held:
            if run.writes != self._writes:
                # The rest would not fit the groups read before the change.
                self.check()
                return
            run.stop, run.held = "", False
            run.progress.resume()
            self._read_check(run)
        self.refresh_page()

    def _cancel_run(self) -> None:
        kind, run = self._run_state().kind, self._check_run
        if kind == "plan":
            self._cancel_plan()
        elif kind == "bytes":
            cancel_after_asking(self._window, self.exact_job)
        elif kind == "remove":
            cancel_after_asking(self._window, self.dedupe_job)
        elif run is not None:
            # What it found until now, at once: the groups being read end by themselves.
            run.stop = "cancel"
            self._checks.discard()
            run.check = run.check.left_here()
            self._on_checked("check", run.check)
        self.refresh_page()

    # Remove ------------------------------------------------------------------------------------

    def _removal_blocked_reason(self) -> str:
        window = self._window
        if window._safe_mode:
            return msg.LOOK_ALIKES_SAFE()
        if self.dedupe_job.active() or self.exact_job.active():
            return ""  # the page's own run line says so
        if not window._has_active_job(ignore_identification=True):
            return ""
        duplicates = getattr(window, "duplicates_controller", None)  # None until its page opens
        if duplicates is not None and duplicates.write_running():
            return msg.LOOK_REMOVING()
        if window.job_thread("full_auto_end") is not None:
            return msg.LOOK_AUTO_WAIT()
        name = next(
            (
                job.label
                for job in window.shell.running_jobs()
                if job.key != "identification" and job.key in window._CONFLICTING_JOBS
            ),
            "the running job",
        )
        return f"Available when {name} finishes."

    def _recovery_options(self) -> tuple[str | None, bool, RemovalDestination]:
        settings = self._window._user_settings
        return (
            settings.backup_directory,
            settings.plex_playlist_carry,
            settings.local_removal_destination,
        )

    @Slot()
    def remove_marked(self) -> None:
        """Plan the removal of the marked copies from what the page shows, then ask."""

        page = self._tool_page()
        marks = tuple((row.found, row.marked) for row in page.model.marks())
        if self._plan_run is not None or not marks:
            return
        if (
            page.removable_paths is not None
            and not set(page.marked_copies()) <= page.removable_paths
        ):
            self._say(msg.LOOK_ALIKES_CONTEXT(), "danger")
            return
        if reason := self._removal_blocked_reason():
            self._say(reason, "danger")
            return
        asked = for_one_question(marks)
        groups = tuple(chosen(found, remove) for found, remove in asked)
        if not self._window.backup_controls.ensure_removal_location(
            [file.path for group in groups for file in group.goes]
        ):
            self._say(msg.LOOK_ALIKES_PLAN_STOPPED())
            return
        self._plan(_PlanRun(groups, waiting=len(marks) - len(asked)))

    def _plan(self, run: _PlanRun) -> None:
        """Preview the removal off the GUI thread: nothing is written."""

        self._plan_run = run
        page = self._tool_page()
        page.lock(group.key for group in run.groups)
        page.outcome.show_outcome("")
        make_service, options = self._window._create_ui_automation_service, _choice(run)

        def work(_step: object) -> tuple[_PlanRun, dict[str, Any]]:
            return run, make_service().preview_duplicate_copies_removal(
                paths=(), chosen=run.groups, **options
            )

        self._read(self._plans, "plan", work)
        self.refresh_page()

    def _cancel_plan(self) -> None:
        if self._plan_run is not None:
            self._plans.discard()
            self._end_plan(self._kept_words())

    def _kept_words(self) -> str:
        """Nothing was moved now: the choices stay, or the removal stays paused."""

        run = self._plan_run
        if run is not None and run.carried:
            return msg.LOOK_ALIKES_STILL_PAUSED(n=len(run.groups))
        return msg.LOOK_ALIKES_PLAN_STOPPED()

    def _held_words(self, why: str) -> str:
        """Something is in the way of the whole removal, so nothing was moved."""

        run = self._plan_run
        if run is not None and run.carried:
            return f"{why.rstrip('. ')}. {self._kept_words()}"
        return msg.LOOK_ALIKES_NOTHING_HELD(why=why.rstrip(". "))

    def _end_plan(self, text: str = "", tone: Tone = "neutral") -> None:
        """Nothing was moved: the choices stay, and the page is free again."""

        run, self._plan_run = self._plan_run, None
        if self.page is not None:
            # The groups of a paused removal wait for Continue.
            self.page.lock(
                group.key for group in (run.groups if run is not None and run.carried else ())
            )
        if text:
            self._say(text, tone)
        self.refresh_page()

    @Slot(str, str)
    def _on_plan_failed(self, _phase: str, message: str) -> None:
        if self._plan_run is not None:
            detail = safe_status_error(message)
            self._end_plan(msg.LOOK_ALIKES_PLAN_FAILED(detail=detail), "danger")

    @Slot(str, object)
    def _on_planned(self, _phase: str, result: object) -> None:
        run, preview = cast("tuple[_PlanRun, dict[str, Any]]", result)
        if self.page is None or self._plan_run is not run:
            return
        try:
            self._answer_plan(self.page, run, preview)
        except Exception as exc:
            # The page never stays at "Planning the removal", whatever goes wrong here.
            if self._plan_run is not run:
                raise
            self._on_plan_failed("plan", str(exc) or type(exc).__name__)

    def _answer_plan(self, page: LookAlikesPage, run: _PlanRun, preview: dict[str, Any]) -> None:
        from beatneat.ui.look_alikes_question import left_out
        from beatneat.ui.playlist_file_confirmation import choose_playlist_removal

        if preview.get("playlist_choice_required"):
            run.choice = choose_playlist_removal(page, preview.get("affected_playlist_paths") or ())
            if run.choice is None:
                self._end_plan(self._kept_words())
            else:
                self._plan(run)
            return
        changed, held = left_out(preview)
        run.changed, run.held = len(changed), len(held)
        page.model.leave_out(_left_notes(changed))
        page.model.note(_left_notes(held))
        self._read_again(changed)
        if not preview.get("groups") or not preview.get("confirmation_id"):
            why = str(preview.get("removal_refusal") or "") or next(iter(held.values()), "")
            words = self._held_words(why) if why else msg.LOOK_ALIKES_NOTHING_LEFT()
            if run.carried and not held and not why:
                # Every group that the Pause left has changed: nothing of it can go on.
                self.dedupe_durable.finished()
                self.dedupe_job.forget()
                run.carried = False
            self._end_plan(words, "danger")
            return
        self._ask_to_remove(run, preview, (*changed.values(), *held.values()))

    def _ask_to_remove(
        self, run: _PlanRun, preview: dict[str, Any], reasons: tuple[str, ...]
    ) -> None:
        """The question. Yes starts exactly this plan."""

        from beatneat.ui.duplicates_presenter import removal_preview_refusal
        from beatneat.ui.look_alikes_question import left_out_problems, removal_question
        from beatneat.ui.playlist_file_confirmation import playlist_removal_arguments

        window = self._window
        if refusal := removal_preview_refusal(preview):
            self._record_duplicate_operation_event(
                operation_id=uuid4().hex,
                transaction_kind="duplicate_remove",
                event_type="BLOCKED",
                source_path=_SOURCE,
                message=refusal,
            )
            self._end_plan(self._held_words(refusal), "danger")
            return
        if self._keepers.conflicts(preview):
            from beatneat.ui.messages_duplicates import DUP_KEEP_BLOCKED

            self._end_plan(DUP_KEEP_BLOCKED(), "danger")
            return
        options = self._recovery_options()
        spec = removal_question(
            preview,
            run.groups,
            window._user_settings,
            problems=left_out_problems(reasons, run.waiting),
        )
        if not confirm_write(window, spec):
            self._record_duplicate_operation_event(
                operation_id=uuid4().hex,
                transaction_kind="duplicate_remove",
                event_type="CANCELLED",
                source_path=_SOURCE,
                message="Auto Deduplicate cancelled; all files remain unchanged.",
            )
            self._end_plan(self._kept_words())
        elif self._recovery_options() != options:
            self._end_plan(msg.LOOK_ALIKES_OPTIONS_CHANGED(), "danger")
        elif reason := self._duplicate_write_refusal(ask=True, retry=self._again_after_switch(run)):
            self._end_plan(reason, "danger")
        else:
            self._plan_run = None
            self._start_auto_deduplicate(run, preview, playlist_removal_arguments(preview))

    def _again_after_switch(self, run: _PlanRun) -> SameClick:
        if run.carried:
            return SameClick(self._continue_run, lambda: run.groups, "Continue")
        return SameClick(self.remove_marked, self._tool_page().marked_copies, "Remove copies")

    def _continue_saved_dedupe(self, saved: JobCheckpoint) -> bool:
        """Continue after a Pause (this session's, or one a restart restored): the groups that
        were not started are planned and asked about again, and the removal goes on once you
        confirm them (0.8.62: Continue never renews the confirmation silently). False: nothing
        started yet; the job stays paused until then."""

        if self._window._has_active_job(ignore_identification=True) or self._plan_run is not None:
            return False
        groups = _saved_groups(saved.details)
        page = self._tool_page()
        tools = getattr(self._window, "tools_workspace", None)  # built when first opened
        if tools is None or tools.pages.currentWidget() is not page:
            self.open_tool()
        if not groups:
            self.dedupe_durable.finished()
            self.dedupe_job.forget()
            self._say(msg.LOOK_ALIKES_PAUSE_LOST(), "danger")
            return False
        # After this Continue returned: it holds the job paused until the answer.
        QTimer.singleShot(0, self._window, lambda: self._plan_the_rest(groups))
        return False

    def _plan_the_rest(self, groups: tuple[ChosenGroup, ...]) -> None:
        if (
            not self.dedupe_durable.ready()
            or self.dedupe_job.active()
            or self._plan_run is not None
        ):
            return
        run = _PlanRun(groups, carried=True)
        if reason := self._duplicate_write_refusal(ask=True, retry=self._again_after_switch(run)):
            self._say(reason, "danger")
            self.refresh_page()
        else:
            self._plan(run)

    def _discard_auto_deduplicate(self) -> None:
        """0.8.61: Cancel forgets the confirmed groups a Pause left. Their copies stay marked."""

        if self.page is not None:
            self.page.lock(())
            self._say(msg.LOOK_ALIKES_DISCARDED())

    def _start_auto_deduplicate(
        self, run: _PlanRun, preview: Mapping[str, Any], options: Mapping[str, Any]
    ) -> None:
        from beatneat.ui.look_alikes_question import group_key

        token = ScanCancellationToken()
        relay = self.dedupe_job.relay(self._window)
        planned = {str(group["group_id"]): group_key(group) for group in preview["groups"]}
        groups = tuple(group for group in run.groups if group.key in set(planned.values()))
        make_service = self._window._create_ui_automation_service
        confirmation = str(preview["confirmation_id"])

        def execute() -> Removed:
            service = make_service()
            before = DuplicateRecoveryEventStore(self._window._session_factory).list_recent(limit=1)
            try:
                result = service.execute_duplicate_copies_removal(
                    paths=(),
                    chosen=run.groups,
                    confirmation_id=confirmation,
                    progress=lambda done, total, _words: relay.report(done, total),
                    is_cancelled=token.checkpoint,
                    **options,
                )
            except Exception as exc:
                # Copies may have moved: the page shows them with their Undo, whatever failed
                # after them.
                moved = self._journaled(groups, before[0].sequence if before else 0)
                if not moved:
                    raise
                return Removed(moved, ended=str(exc) or type(exc).__name__)
            return _removed(result, planned, groups)

        self._removal = run
        page = self._tool_page()
        page.lock(group.key for group in groups)
        page.outcome.show_outcome("")
        self.dedupe_job.cancellation = token
        self.dedupe_job.begin(len(groups), carried=run.carried)
        self.dedupe_job.thread = QThread(self._window)
        self.dedupe_job.worker = FilePreflightWorker(execute)
        self.dedupe_job.worker.moveToThread(self.dedupe_job.thread)
        self.dedupe_job.worker.finished.connect(self._on_auto_deduplicate_finished)
        self.dedupe_job.worker.failed.connect(self._on_auto_deduplicate_failed)
        self.dedupe_job.worker.finished.connect(self.dedupe_job.worker.deleteLater)
        self.dedupe_job.worker.failed.connect(self.dedupe_job.worker.deleteLater)
        self.refresh_page()
        thread_lifetime.start_worker(self.dedupe_job.thread, self.dedupe_job.worker)

    def _journaled(self, groups: Iterable[ChosenGroup], after: int) -> dict[Path, str]:
        """The copies of these groups that the journal says moved since ``after``."""

        store = DuplicateRecoveryEventStore(self._window._session_factory)
        moved: dict[Path, str] = {}
        for path in (file.path for group in groups for file in group.goes):
            for event in store.completed_for_source(
                transaction_kind="library_delete", source_path=path
            ):
                if event.sequence > after:
                    details = cast("dict[str, Any]", event.payload.get("details") or {})
                    managed = details.get("destination") == "managed_recovery"
                    moved[path] = event.operation_id if managed else ""
        return moved

    def _finish_auto_deduplicate_thread(self) -> bool:
        thread = self.dedupe_job.thread
        if thread is not None and thread_lifetime.release_worker(thread, self.dedupe_job.worker):
            thread.deleteLater()
        self.dedupe_job.thread = None
        self.dedupe_job.worker = None
        self.dedupe_job.release()
        close_after = self._window._close_after_scan
        self._window._close_after_scan = False
        return close_after

    @Slot(object)
    def _on_auto_deduplicate_finished(self, result: object) -> None:
        elapsed = job_seconds(self.dedupe_job.thread)
        # 0.8.61: read before the job is released (a released Cancel forgets it was asked).
        cancelled = self.dedupe_job.cancel_requested
        close_after = self._finish_auto_deduplicate_thread()
        self._window.inventory_model.reload()
        self._writes += 1
        self._window.job_surface_controller.refresh_job_drawer()
        if hasattr(self._window, "activity_controller"):
            self._window.activity_controller.mark_stale()
        if not isinstance(result, Removed):
            self._on_auto_deduplicate_failed("Auto Deduplicate returned no usable result.")
            return
        self._show_moved(result, waiting=() if cancelled else result.left)
        count = len(result.moved)
        activity = (
            [(msg.LOOK_ALIKES_ACTIVITY(), partial(self._show_in_activity, result))]
            if any(result.moved.values())
            else []
        )
        if result.left and not cancelled:
            # 0.8.22: paused between groups; Continue removes the groups left (0.8.62: kept
            # on disk, and confirmed again first).
            self.dedupe_durable.keep(
                [group.key for group in result.left],
                details={"groups": [group.document() for group in result.left]},
            )
        else:
            self.dedupe_durable.finished()
        if result.ended or result.not_moved:
            words = self._trouble_words(result)
            if result.left and not cancelled:
                words = f"{words} {msg.LOOK_ALIKES_PAUSED_CARD(n=count)}"
            self._say(self._with_the_rest(words), "danger", activity)
            self._window._show_operation_warning("Auto Deduplicate stopped", words)
        elif result.left and cancelled:
            # 0.8.61: Cancel: the copies moved stay moved (Undo brings them back).
            self._say(
                self._with_the_rest(msg.LOOK_ALIKES_CANCELLED_CARD(n=count)), actions=activity
            )
        elif result.left:
            self._say(msg.LOOK_ALIKES_PAUSED_CARD(n=count), actions=activity)
        else:
            words = self._moved_words(result)
            # Green is for a job that left nothing open.
            left = self._removal.changed + self._removal.held + result.beside_stayed
            self._say(words, "ok" if self._tool_page().whole and not left else "neutral", activity)
            # 0.8.4 (part B): a completion message instead of a dialog; an open page says it.
            if self.page is not None and not self.page.isVisibleTo(self._window):
                self._window.shell.announce(
                    msg.LOOK_ALIKES_WENT(n=count),
                    words,
                    view=self.open_tool,
                    undo=self.undo_last_duplicate_recovery if self._undoable else None,
                    elapsed_seconds=elapsed,
                )
        self._tool_page().outcome.show_files(result.moved, undo=all(result.moved.values()))
        self.refresh_page()
        if close_after:
            self._window.close()

    def _show_moved(self, result: Removed, waiting: tuple[ChosenGroup, ...]) -> None:
        """The page follows what moved, and Undo takes back this removal. The groups that wait
        for a Continue keep the choices that were confirmed."""

        if not self._removal.carried:
            self._undoable, self._beside = {}, set()
        self._undoable |= {operation: path for path, operation in result.moved.items() if operation}
        self._undoable |= result.beside
        self._beside |= set(result.beside)
        self._put_back = []
        page = self._tool_page()
        page.lock(group.key for group in waiting)
        if result.moved and (duplicates := getattr(self._window, "duplicates_controller", None)):
            duplicates.refresh_after_copies_changed()
        self._show_undoable()
        touched = set(page.model.took(result.moved))
        if result.ended:
            # Whatever broke off, the page shows its groups as they are now.
            touched.update(group.key for group in self._removal.groups)
        for unsure in (False, True):
            # A group it could not finish is decided again, and its line says why.
            notes = {each.key: _why(each) for each in result.not_moved if each.unsure is unsure}
            page.model.leave_out(notes, unsure=unsure)
            touched.update(notes)
        self._read_again(touched)
        if result.moved and not page.model.marks():
            page.show_chip("removed")

    def _show_undoable(self) -> None:
        if self.page is not None:
            copies = len(self._undoable.keys() - self._beside)
            self.page.set_undoable(copies or len(self._undoable))

    def _with_the_rest(self, words: str) -> str:
        """``words``, and how many groups of this removal were not reached."""

        model = self._tool_page().model
        rows = [model.group(group.key) for group in self._removal.groups]
        left = sum(1 for row in rows if row is not None and row.marked and not row.note)
        return f"{words} {msg.LOOK_ALIKES_NOT_REACHED(n=left)}" if left else words

    @staticmethod
    def _trouble_words(result: Removed) -> str:
        count = len(result.moved)
        if result.ended:
            return msg.LOOK_ALIKES_ENDED_CARD(n=count, detail=safe_status_error(result.ended))
        first = result.not_moved[0]
        words = (
            msg.LOOK_ALIKES_UNSURE(name=str(first.path))
            if first.unsure
            else msg.LOOK_ALIKES_STOPPED_CARD(n=count, name=str(first.path), detail=first.why)
        )
        more = len(result.not_moved) - 1
        return f"{words} {msg.LOOK_ALIKES_NOT_BACK_MORE(n=more)}." if more else words

    def _moved_words(self, result: Removed) -> str:
        count = len(result.moved)
        binned = {not operation for operation in result.moved.values()}
        if len(binned) > 1:
            said = [msg.LOOK_ALIKES_REMOVED_BOTH(n=count)]
        else:
            place = msg.LOOK_ALIKES_PLACE_BIN if True in binned else msg.LOOK_ALIKES_PLACE_RECOVERY
            said = [msg.LOOK_ALIKES_REMOVED_CARD(n=count, place=place())]
        if result.beside:
            said.append(msg.LOOK_ALIKES_WENT_ALONG(n=len(result.beside)))
        if result.beside_stayed:
            said.append(msg.LOOK_ALIKES_BESIDE_STAYED(n=result.beside_stayed))
        if self._removal.changed:
            said.append(msg.LOOK_ALIKES_LEFT_CARD(n=self._removal.changed))
        if self._removal.held:
            said.append(msg.LOOK_ALIKES_HELD_CARD(n=self._removal.held))
        return " ".join(said)

    def _show_in_activity(self, result: Removed) -> None:
        operations = [operation for operation in result.moved.values() if operation]
        self._window.activity_controller.focus_operation(operations[-1])

    @Slot(str)
    def _on_auto_deduplicate_failed(self, message: str) -> None:
        """It ended before the first copy moved: the choices stay, and the groups are read
        again."""

        close_after = self._finish_auto_deduplicate_thread()
        self.dedupe_durable.finished()
        safe_message = safe_status_error(message)
        if self.page is not None:
            self.page.lock(())
        self.library_changed()
        self._read_again(group.key for group in self._removal.groups)
        self._say(msg.LOOK_ALIKES_REMOVE_FAILED(detail=safe_message), "danger")
        self._window._show_operation_warning("Auto Deduplicate failed", safe_message)
        self.refresh_page()
        if close_after:
            self._window.close()

    # After a removal or its Undo -------------------------------------------------------------

    @Slot()
    def _read_copy_facts(self) -> None:
        """Read only visible copies, including after removal and Undo. Never reuse stale plays."""
        from beatneat.automation.duplicate_plex_refresh import configuration_key, read_copy_facts

        self._facts_request += 1
        request = self._facts_request
        page, window = self.page, self._window
        if page is None:
            return
        page.group.show_plex(())
        if window._safe_mode or not window._user_settings.plex_enabled:
            return
        configuration = configuration_key(window._user_settings)
        if not configuration:
            return
        copies = tuple(
            (card.identity, str(card.path)) for card in page.group.cards if not card.went
        )
        create_service = window._create_ui_automation_service

        def read(_step: object) -> object:
            return request, configuration, read_copy_facts(create_service(), configuration, copies)

        self._read(self._facts, "copy_facts", read)

    @Slot(str, object)
    def _on_copy_facts(self, _phase: str, result: object) -> None:
        from beatneat.automation.duplicate_plex_refresh import configuration_key

        request, configuration, facts = cast("tuple[int, str, tuple[PlexFact, ...]]", result)
        if (
            request == self._facts_request
            and self.page is not None
            and self.page.in_group
            and not self._window._safe_mode
            and configuration_key(self._window._user_settings) == configuration
        ):
            self.page.group.show_plex(facts)

    def _read_again(self, keys: Iterable[str]) -> None:
        """Read only these groups again, together with those still waited for."""

        self._again.update(keys)
        if not self._again:
            return
        wanted = tuple(sorted(self._again))
        service, settings = self._service(), self._window._user_settings

        def work(_step: object) -> tuple[tuple[str, ...], tuple[LookAlike, ...]]:
            groups = service.read_look_alikes(keys=wanted, member_limit=GROUP_COPIES)
            return wanted, tuple(look_alike(group, settings) for group in groups)

        self._read(self._reads, "groups", work)

    @Slot(str, object)
    def _on_read_again(self, _phase: str, result: object) -> None:
        keys, found = cast("tuple[tuple[str, ...], tuple[LookAlike, ...]]", result)
        self._again.difference_update(keys)
        if self.page is not None:
            self.page.read_again(keys, found)

    @Slot(str, str)
    def _on_read_again_failed(self, _phase: str, message: str) -> None:
        self._again.clear()
        self._say(msg.LOOK_ALIKES_READ_FAILED(detail=safe_status_error(message)), "danger")
        self.library_changed()

    @Slot()
    def _restore_copies(self, paths: Mapping[str, str]) -> None:
        restore = self._window.library_delete_controller
        operations = tuple(paths)
        restore.remember_restorable(operations, paths)
        restore.undo_library_removal(operations, duplicate_copies=True)

    def undo_last_duplicate_recovery(self) -> None:
        """Put back the copies of the last removal, after the restore's own question."""

        if not self._undoable:
            message = "No removal of duplicates can be undone now."
            self._say(msg.RECOVER_NONE(), "danger")
            self._record_duplicate_operation_event(
                operation_id=uuid4().hex,
                transaction_kind="duplicate_restore",
                event_type="BLOCKED",
                source_path="No recovery receipt",
                message=message,
            )
            return
        self._put_back = []
        restore = self._window.library_delete_controller
        operations = tuple(self._undoable)
        restore.remember_restorable(
            operations, {operation: str(path) for operation, path in self._undoable.items()}
        )
        restore.undo_library_removal(operations, duplicate_copies=True)

    def copies_restored(self) -> None:
        """Activity can restore a whole batch without ever opening Duplicates."""

        controller = getattr(self._window, "duplicates_controller", None)
        if controller is None:
            self._copies_restored_before_open = True
        else:
            controller.refresh_after_copies_changed()

    def clear_restored_receipt(self, operation_id: str) -> None:
        """A copy came back, through this page's Undo or from Activity."""

        path = self._undoable.pop(operation_id, None)
        self._writes += 1
        page = self.page
        if page is None:
            return
        self._show_undoable()
        if keys := page.model.came_back(operation_id):
            if path is not None:
                self._put_back.append(path)
            self._read_again(keys)
            if page.model.chip == "removed" and not page.model.counts()["removed"]:
                page.show_chip("open")

    def restore_ended(
        self,
        asked: Iterable[str],
        left: Sequence[NotRestored],
        *,
        playlists: str = "",
        carry_stays: bool = False,
        in_plex: str = "",
    ) -> None:
        """An Undo ended, this page's or one from Activity: how many copies are back, and each
        copy of this page that is not, with the reason. ``playlists``: what is said of the
        playlists that stay as they are; ``in_plex``: of the songs in Plex."""

        paths, self._put_back = self._put_back, []
        back = len(paths)
        mine = set(asked) & self._undoable.keys()
        if self.page is None or not (back or mine):
            return
        missing = [each for each in left if each.operation_id in mine]
        said = [msg.LOOK_ALIKES_BACK_CARD(n=back) if back else msg.LOOK_ALIKES_NONE_BACK()]
        if missing:
            said.append(not_back_words(missing))
        if playlists:
            said.append(playlists)
        if carry_stays:
            said.append(msg.LOOK_ALIKES_CARRY_STAYS())
        if in_plex and back:
            said.append(in_plex)
        trouble = bool(missing) or bool(playlists) or carry_stays
        self._say(" ".join(said), "danger" if trouble else "ok" if back else "neutral")
        self.page.outcome.show_files(paths)
        self.refresh_page()

    # What the page and Activity say ----------------------------------------------------------

    def _say(
        self,
        text: str,
        tone: Tone = "neutral",
        actions: Sequence[tuple[str, Callable[[], object]]] = (),
    ) -> None:
        """The page's result card, once the tool was opened."""

        if self.page is not None:
            self.page.outcome.show_outcome(text, tone, actions)

    def _record_duplicate_operation_event(
        self,
        *,
        operation_id: str,
        transaction_kind: DuplicateRecoveryKind,
        event_type: DuplicateRecoveryEventType,
        source_path: Path | str,
        message: str,
    ) -> bool:
        """Record a removal or Undo that never started. A failed record is said."""

        try:
            DuplicateRecoveryEventStore(self._window._session_factory).append(
                operation_id=operation_id,
                transaction_kind=transaction_kind,
                event_type=event_type,
                source_path=source_path,
                message=message,
            )
        except Exception as exc:
            detail = safe_status_error(str(exc) or type(exc).__name__)
            self._window._show_operation_warning(
                "Duplicate operation history unavailable",
                "The operation did not start because its activity record could not be saved.\n\n"
                + detail,
            )
            return False
        self._window.job_surface_controller.refresh_job_drawer()
        return True

    # The byte check --------------------------------------------------------------------------

    @Slot(str)
    def check_bytes(self, key: str) -> None:
        """Compare one group's files byte by byte. The result stands on its copies."""

        row = self._tool_page().model.group(key)
        if row is None:
            return

        if blocking := self._window._blocking_job_key(ignore_identification=True):
            self._say(waits_for(blocking), "danger")
            return
        self.exact_job.cancellation = ScanCancellationToken()
        self.exact_job.begin(None)
        self.exact_job.thread = QThread(self._window)
        self.exact_job.worker = ExactDuplicateWorker(
            # 0.8.62 (T0994): the files Duplicates leaves out are never hashed or grouped.
            ExactDuplicateAnalysisService.for_settings(
                self._window._session_factory, self._window._user_settings
            ),
            row.found.group.fingerprint_digest,
            self.exact_job.cancellation,
            row.found.group.duration_ms,
        )
        self.exact_job.worker.moveToThread(self.exact_job.thread)
        self.exact_job.worker.finished.connect(self._on_exact_duplicate_finished)
        self.exact_job.worker.failed.connect(self._on_exact_duplicate_failed)
        self.exact_job.worker.finished.connect(self.exact_job.thread.quit)
        self.exact_job.worker.failed.connect(self.exact_job.thread.quit)
        self.exact_job.worker.finished.connect(self.exact_job.worker.deleteLater)
        self.exact_job.worker.failed.connect(self.exact_job.worker.deleteLater)
        self.exact_job.thread.finished.connect(self._on_exact_duplicate_thread_finished)
        self.exact_job.thread.finished.connect(self.exact_job.thread.deleteLater)
        self._window.cancel_button.setText(msg.LOOK_CANCEL())
        self._window.cancel_button.setAccessibleName(msg.LOOK_CANCEL_NAME())
        self._window.cancel_button.setToolTip(msg.LOOK_CANCEL_HINT())
        self._window.cancel_button.setEnabled(True)
        self.refresh_page()
        thread_lifetime.start_worker(self.exact_job.thread, self.exact_job.worker)

    @Slot(object)
    def _on_exact_duplicate_finished(self, result: object) -> None:
        if not isinstance(result, ExactDuplicateAnalysis):
            self._on_exact_duplicate_failed("Exact-byte worker returned an invalid result.")
            return
        page = self._tool_page()
        key = group_key(result.fingerprint_digest, result.duration_ms or 0)
        if (row := page.model.group(key)) is not None:
            exact = {
                path: msg.LOOK_EXACT(digest=group.sha256_digest[:12])
                for group in result.exact_groups
                for path in group.members
            }
            differ = msg.LOOK_ALIKES_BYTES_DIFFER() if result.hashed_members > 1 else ""
            words = dict.fromkeys(result.hashed_paths, differ)
            words |= dict.fromkeys(result.left_out_video_paths, msg.LOOK_EXCLUDED())
            words |= dict.fromkeys(result.unavailable_paths, msg.LOOK_ABSENT())
            words |= dict.fromkeys(result.stale_paths, msg.LOOK_STALE())
            words |= exact
            page.group.set_bytes(
                key,
                answer.bytes_words(result),
                {
                    member.path: words.get(member.path, msg.LOOK_ALIKES_BYTES_UNREAD())
                    for member in row.found.members
                }
                if not result.cancelled
                else {},
            )
        self._window.cancel_button.setEnabled(False)
        self._window._configure_cancel_action(fingerprinting=False)

    @Slot(str)
    def _on_exact_duplicate_failed(self, message: str) -> None:
        self._say(f"{msg.LOOK_FAILED()} {safe_status_error(message)}", "danger")
        self._window.cancel_button.setEnabled(False)
        self._window._configure_cancel_action(fingerprinting=False)

    @Slot()
    def _on_exact_duplicate_thread_finished(self) -> None:
        close_after_job = self._window._close_after_scan
        self.exact_job.release()
        self._window._close_after_scan = False
        if close_after_job:
            self._window.close()
        else:
            self._window.library_actions_controller.update_library_actions()
            self.refresh_page()
