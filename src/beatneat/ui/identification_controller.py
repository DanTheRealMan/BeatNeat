"""Identification and Deep Research from the desktop, and the Research workspace's actions.

``IdentificationController`` runs the identification job for the selected tracks (or the ones a
caller passes): provider lookups, or Deep Research for the original album (``IdentificationWorker``
off the GUI thread), with per-file stages, progress and an elapsed/remaining estimate (its
once-a-second timer stops when the window closes), Pause after the current file, Continue from
the files not yet done, and Cancel. It opens Research for the selection or given paths,
refreshes the Research workspace's results and opens a result's proposal in Review.
Identification records proposals for Review; it never writes a media file. The job
(``WindowJob`` key ``identification``, 0.8.22, 0.8.61) has the shared Pause, Continue and Cancel:
Pause ends after the current file and keeps the files left for Continue; Cancel asks first, ends
there and forgets them, so the next research starts over (completed results stay saved). The
injected service factories stay on the window.

0.8.62: the files a Pause (or closing the window) left, and whether it was Deep Research, are
kept on disk (``ui/durable_job``) beside the window's own list of them
(``MainWindow._resumable_identification_paths``), so after a restart the research shows paused
at "N of M tracks done", Start asks "Continue from N of M" or "Start over", and Continue
researches exactly those tracks.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import partial
from itertools import islice
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from PySide6.QtCore import QThread, QTimer, Slot

from beatneat.application.content_classes import personal_recording_reasons
from beatneat.application.home_overview import plural
from beatneat.application.lookup_consent import LOOKUPS_OFF_NOW
from beatneat.application.research_outcomes import (
    CHUNK,
    LEFT_OUT,
    ResearchScope,
    ResearchState,
    read_filtered_scope,
    read_scope,
    read_tracks,
)
from beatneat.config import UserSettings
from beatneat.db.workflow_activity_repository import usual_seconds
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot
from beatneat.ui import review_messages as words
from beatneat.ui import thread_lifetime
from beatneat.ui.activity_strip import say_progress
from beatneat.ui.background_workers import IdentificationWorker, ScanCancellationToken
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.job_choices import (
    cancel_after_asking,
    confirm_cancel,
    guard_start,
    paused_with_work,
)
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.research_page import CHOSEN, FOLDER, NEW, SELECTED
from beatneat.ui.research_results import ResearchResults, Waiting, error_sentence
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.window_jobs import ITEM_LOOP, JobController, JobState, WindowJob
from beatneat.ui.window_text import measured_time_left, safe_status_error

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.research_page import ResearchPage

_SCOPE = "research_scope"


def research_outcome(proposals: int, current: int, missing: int, skipped: int, failed: int) -> str:
    parts = (
        (proposals, words.RESEARCH_FACT_PROPOSALS),
        (current, words.RESEARCH_ALREADY),
        (missing, words.RESEARCH_NOT_FOUND),
        (skipped, words.RESEARCH_SKIPPED),
        (failed, words.RESEARCH_ERRORS),
    )
    return ", ".join(label(n=n) for n, label in parts if n) or words.RESEARCH_FACT_PROPOSALS(n=0)


class IdentificationController(JobController):
    """Runs identification and Deep Research jobs and the Research workspace's actions."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.22: the job on the job base, with the shared Pause, Continue and Cancel.
        self.job: WindowJob[IdentificationWorker] = WindowJob(
            "identification",
            closing_status="Cancelling identification before exit...",
            label="Researching",
            controls=ITEM_LOOP,
            on_stop=self._stop_after_current_file,
            on_continue=self._continue_remaining,
            continue_ready=lambda: bool(self._window._resumable_identification_paths),
            on_state=self._job_state_changed,
            on_discard=self._discard_remaining,
        )
        self._identification_paths: tuple[Path, ...] = ()
        self._identification_completed_paths: set[Path] = set()
        self._identification_workflow_operation_id: str | None = None
        self._identification_current_path: Path | None = None
        self._identification_current_index = 0
        self._identification_total = 0
        self._identification_current_stage = "Preparing provider lookup"
        self._identification_mode: Literal["identification", "deep_research"] = "identification"
        self._identification_started_at = 0.0
        self._identification_elapsed_timer = QTimer(self._window)
        self._identification_elapsed_timer.setInterval(1_000)
        self._identification_elapsed_timer.timeout.connect(self._update_identification_elapsed)
        self.results = ResearchResults(self._window, self._waiting_tracks)
        self.results.settled.connect(self._go_on_with_deep_research)
        self._count_stop = Event()
        self._scope_runner = TaskRunner(self._window)
        self._scope_runner.progress.connect(self._count_progress)
        self._scope_runner.succeeded.connect(self._research_scope_ready)
        self._scope_runner.failed.connect(self._research_scope_failed)
        # 0.9.9: which tracks the Research page would research (its drop-down), and whether
        # they start as soon as they are counted.
        self._scope_kind: str | None = None
        # How long a track took in earlier runs, read by each count (0.9.13).
        self._paces: dict[str, float | None] = {}
        self._scope_folder: Path | None = None
        self._scope: ResearchScope | None = None
        # The exact tracks the page was opened with (its "3 chosen tracks").
        self._chosen_paths: tuple[Path, ...] = ()
        # What the page's list leaves out (``ResearchPage.left_out``), with the list it is about.
        self._left_out: tuple[tuple[Path, ...], tuple[int, int, int]] = ((), (0, 0, 0))
        self._start_when_read = False
        # Deep research on the tracks this run could not place, once it ended.
        self._deep_afterwards = False
        self._deep_waits = False
        # A job of another part the page started and follows (the background server's run, or
        # library processing).
        self._followed: WindowJob[Any] | None = None
        self._followed_paths: tuple[Path, ...] = ()
        self._followed_operation = ""
        # Every track of the running or paused research, the ones done before a Pause too.
        self._run_paths: tuple[Path, ...] = ()
        # This controller's run was started on the page (not by Review or the Assistant).
        self._from_page = False
        # 0.8.62: the tracks a Pause left, on disk. The window's own list stays what Continue
        # and the research panel read; the checkpoint mirrors it and brings it back after a
        # restart (``restore_paused``).
        self.durable = DurableJob(
            self.job, checkpoint_store(window), start_rest=lambda _saved: self._continue_remaining()
        )
        self.job.on_continue = self._continue_remaining
        self.job.continue_ready = lambda: bool(self._window._resumable_identification_paths)

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.job,)

    def ask_before_starting(self) -> Literal["start", "continued", "not_now"]:
        """0.8.62 (round 2): every entry point that starts Identify or Deep Research (Review's
        recheck, the Assistant's offer, the Library and research pages) asks first when a
        research is paused: "Continue from N of M" (the paused one goes on), "Start over" (its
        progress is discarded; the caller starts fresh) or "Not now"."""

        if not paused_with_work(self.job):
            return "start"
        if guard_start(self._window, self.job):
            return "start"
        return "continued" if self.job.active() else "not_now"

    def restore_paused(self) -> None:
        """0.8.62, once the window is built: research an earlier session paused shows paused at
        its position, so Start asks Continue or Start over and the panel offers Continue."""

        saved = self.durable.restore()
        if saved is None:
            return
        self._window._resumable_identification_paths = saved.paths()
        # 0.9.9: the Research page lists the whole run: what it did and what is left.
        listed = tuple(Path(path) for path in saved.details.get("listed", ()))
        self._run_paths = self._window._research_paths = (*listed, *saved.paths())
        self._from_page = True
        self._identification_mode = (
            "deep_research" if saved.details.get("mode") == "deep_research" else "identification"
        )
        self.job.label = (
            "Deep research" if self._identification_mode == "deep_research" else "Researching"
        )
        self.job.unit = "tracks"
        if self._window._resumable_library_processing_paths:
            return  # the panel shows the paused processing first (Continue does it first)
        name = "Deep Research" if self._identification_mode == "deep_research" else "Research"
        self._window.library_workspace.set_identification_activity(
            f"{name} paused · {saved.done:,} of {saved.total:,} tracks done; completed results "
            "are saved. Continue researches the rest.",
            active=False,
            resumable=True,
        )

    def _keep_remaining(self) -> None:
        """Mirror the window's list of the tracks left on disk (empty: nothing to continue),
        with the run's other tracks: after a restart its results count them too (0.9.9)."""

        remaining = self._window._resumable_identification_paths
        left = frozenset(remaining)
        self.durable.keep(
            remaining,
            details={
                "mode": self._identification_mode,
                "listed": [str(path) for path in self._run_paths if path not in left],
            }
            if remaining
            else None,
        )

    def _stop_after_current_file(self) -> None:
        """Pause (or Cancel): end after the current file; completed results stay saved."""

        if self.job.cancellation is not None:
            self.job.cancellation.request_stop_after_current()
        self._window._identification_pause_requested = False
        self._window.library_workspace.set_identification_activity(
            "Cancelling after the current file; completed results will remain saved."
            if self.job.cancel_requested
            else "Pausing after the current file; completed results will remain saved and "
            "Continue does the rest.",
            active=True,
        )
        self._window.library_page.pause_identification_button.setEnabled(False)
        self._window.library_page.cancel_identification_button.setEnabled(False)

    def _discard_remaining(self) -> None:
        """0.8.61: Cancel forgets the files a Pause left, so the next research starts over."""

        had = bool(self._window._resumable_identification_paths)
        self._window._resumable_identification_paths = ()
        self.durable.finished()
        if had and not self.job.active():
            self._window.library_workspace.set_identification_activity(
                "Research cancelled; completed results stay saved.", active=False
            )

    def _continue_remaining(self) -> bool:
        if (
            not self._window._resumable_identification_paths
            or self._window._reject_start_while_busy()
        ):
            return False
        self._resume_identification_paths()
        return self.job.active()

    def _job_state_changed(self, state: JobState) -> None:
        """Pause or Continue from the shared controls: the Library's research panel follows."""

        if state == "paused":
            self._window._identification_pause_requested = True
            self._window.library_workspace.set_identification_activity(
                "Pause requested; the active file or provider request will finish first.",
                active=True,
                paused=True,
            )
        elif state == "running":
            self._window._identification_pause_requested = False
            self._window.library_workspace.set_identification_activity(
                "Processing continuing from the next safe file boundary...",
                active=True,
            )
        self._window.research_workspace.refresh_job()

    @Slot()
    def shutdown(self) -> None:
        """The window is closing: the job's once-a-second elapsed timer stops."""

        self._identification_elapsed_timer.stop()
        self.results.shutdown()
        self._count_stop.set()
        self._scope_runner.discard()

    # The Research page (0.9.9: ``ui/research_page.py``) --------------------------------------

    def connect_research_page(self, page: ResearchPage) -> None:
        """What the page asks for."""

        page.scope_requested.connect(self._scope_chosen)
        page.count_cancelled.connect(self._stop_count)
        page.research_requested.connect(self.start_research_workspace)
        page.deep_research_requested.connect(self.start_deep_research)
        page.fingerprint_requested.connect(self.fingerprint_and_research)
        page.library_requested.connect(self._show_in_library)
        page.review_requested.connect(self._show_in_review)
        page.proposal_requested.connect(self.open_research_proposal)
        page.settings_requested.connect(
            lambda: self._window.navigation_controller.setup_open_settings("musicbrainz_enabled")
        )
        page.results_requested.connect(self._read_followed)
        page.came_back.connect(self._page_came_back)
        page.job_ended.connect(self._page_job_ended)

    def research_jobs(self) -> list[WindowJob[Any]]:
        """The jobs the page follows: this controller's and one it started elsewhere. The one
        that runs comes first: the page shows it, and its Pause and Cancel act on it."""

        followed = self._following()
        jobs = [self.job] if followed is None else [followed, self.job]
        return sorted(jobs, key=lambda job: not job.active())

    def _following(self) -> WindowJob[Any] | None:
        """The other part's job the page started, while it runs or is paused."""

        job = self._followed
        return job if job is not None and (job.active() or job.can_continue()) else None

    @property
    def research_page_opened(self) -> bool:
        """Whether the page has its choice of tracks. Built ahead, it waits for its opening."""

        return self._scope_kind is not None

    def research_page_shown(self) -> None:
        """The page opened: count the tracks it would research again (the Library's selection may
        have changed), and read the results."""

        if self._start_when_read:
            return  # the start reads them
        self.refresh_research_results()
        if self.job.active():
            return
        kind = self._scope_kind
        if kind is None or kind == SELECTED:
            selected = self._window.library_actions_controller.inventory_selection_count()
            # Library selects its first row by itself: one row alone is no choice to start from.
            kind = SELECTED if selected > (0 if kind else 1) else NEW
        self.choose_research_scope(kind, self._scope_folder)

    @Slot()
    def _page_came_back(self) -> None:
        """In view again without being opened (Tools was left and chosen again): tracks may have
        been researched, approved or selected meanwhile. An opening counts by itself."""

        if self._scope is not None:
            self.research_page_shown()

    @Slot(str, object)
    def _scope_chosen(self, kind: str, folder: Path | None) -> None:
        """The drop-down: tracks that got no fingerprint may be tried again."""

        self._window.research_workspace.print_tried.clear()
        self.choose_research_scope(kind, folder)

    @Slot(str, object)
    def choose_research_scope(self, kind: str, folder: Path | None = None) -> None:
        """Count the tracks of one choice of the page's drop-down."""

        self._scope_kind, self._scope_folder, self._scope = kind, folder, None
        self._start_when_read = False
        self._read_research_scope()

    @Slot(str, int, int, str)
    def _count_progress(self, _phase: str, done: int, _total: int, _text: str) -> None:
        self._window.research_workspace.count_progress(done)

    @Slot()
    def _stop_count(self) -> None:
        self._count_stop.set()
        self._start_when_read = False
        self._scope_runner.discard()
        self._window.research_workspace.count_stopped()

    def _read_research_scope(self, counted: ResearchScope | None = None) -> None:
        """Count the choice's tracks. ``counted``: the selected tracks as they were counted
        before, not the Library's selection now."""

        window = self._window
        kind, folder = self._scope_kind or SELECTED, self._scope_folder
        window.research_workspace.set_scope(kind, None, folder=folder)
        factory = window._session_factory
        self._count_stop.set()
        stop = self._count_stop = Event()
        read: Callable[..., ResearchScope]
        if kind in {CHOSEN, SELECTED}:
            paths = (
                self._chosen_paths
                if kind == CHOSEN
                else counted.paths
                if counted is not None
                else window.library_actions_controller.selected_inventory_paths()
            )
            read = partial(read_scope, factory, paths)
        else:
            read = partial(
                read_filtered_scope,
                factory,
                self._scope_filter(folder if kind == FOLDER else None),
                only_new=kind == NEW,
                leave_out=personal_recording_reasons(window._user_settings),
            )
        # A synchronous embedder can also have a library larger than the first page.
        if not window._defer_startup_work and window.inventory_model.total_rows <= 500:
            scope = read()
            self._paces.update(usual_seconds(factory, "identify", "fingerprint"))
            self._research_scope_ready(_SCOPE, (kind, scope))
            return

        paces = self._paces

        def count(report: Progress) -> tuple[str, ResearchScope]:
            def progress(done: int) -> None:
                if stop.is_set():
                    raise InterruptedError
                report(done, 0, "")

            with long_lived_build():
                scope = read(progress=progress)
            paces.update(usual_seconds(factory, "identify", "fingerprint"))
            return kind, scope

        def start() -> None:
            self._scope_runner.start(_SCOPE, count)

        self._scope_runner.replace_when_idle(start)

    def _scope_filter(self, folder: Path | None) -> InventoryFilter:
        """The Library's folders and files, or one folder."""

        scan = self._window.scan_controller
        roots = tuple(scan.roots_from_model()) if folder is None else (ScanRoot(folder),)
        files = tuple(scan._selected_scope_files) if folder is None else ()
        return InventoryFilter(
            scope_roots=roots,
            scope_files=files,
            scope_required=bool(roots or files),
            include_unavailable=False,
        )

    @Slot(str, object)
    def _research_scope_ready(self, _phase: str, result: tuple[str, ResearchScope]) -> None:
        kind, scope = result
        if kind != self._scope_kind:
            return
        window = self._window
        self._scope = scope
        if scope.moved:
            moved = dict(scope.moved)  # BeatNeat renamed these since they were chosen
            chosen = (moved.get(path, path) for path in self._chosen_paths)
            self._chosen_paths = tuple(dict.fromkeys(chosen))
        window.research_workspace.set_scope(
            kind,
            scope,
            folder=self._scope_folder,
            seconds_each=self._paces.get("identify"),
            print_seconds=self._paces.get("fingerprint"),
        )
        start, self._start_when_read = self._start_when_read, False
        if start:
            self._start_research(scope)

    @Slot(str, str)
    def _research_scope_failed(self, _phase: str, message: str) -> None:
        self._start_when_read = False
        self._window.research_workspace.tell(
            words.RESEARCH_UNCOUNTED(error=error_sentence(message)),
            "danger",
            ((words.MATCHES_TRY_AGAIN(), self._read_research_scope),),
        )

    def start_research_workspace(self) -> None:
        """Research the tracks the page shows (0.8.61: a paused research asks first: Continue
        from where it paused, or Start over). Tracks without a fingerprint are left out and
        listed (0.9.9: one of them kept all the others from starting)."""

        self._start_when_read = False
        if not self._may_start():
            if self._scope is None:
                self._read_research_scope()  # the page still says what is chosen
            self.refresh_research_results()
            return
        if self._scope is None or self._scope_kind == SELECTED:
            # Not counted yet; selected tracks may have got their fingerprints since.
            if self._scope_kind is None:
                self._chosen_paths = self._window._research_paths
                self._scope_kind = CHOSEN if self._chosen_paths else SELECTED
            self._start_when_read = True
            self._read_research_scope(self._scope)
            return
        self._start_research(self._scope)

    def _may_start(self) -> bool:
        """Nothing else runs, and a paused research of this window may be replaced."""

        window = self._window
        if window._reject_start_while_busy():
            window.research_workspace.tell(window.status_label.text())
            return False
        paused = self._following()
        # A run paused on the background server asks by itself (``TrackServerRuns.start``).
        if paused is not None and not paused.key.startswith("track_server_run"):
            return guard_start(window, paused) and guard_start(window, self.job)
        return guard_start(window, self.job)

    def _start_research(self, scope: ResearchScope) -> None:
        window, page = self._window, self._window.research_workspace
        if window._reject_start_while_busy():
            page.tell(window.status_label.text())
            return
        page.tell("")
        if not scope.ready:
            # The page's own words say why (nothing is chosen, or no track has a fingerprint).
            self._show_scope_results(scope)
            return
        if not window._provider_settings_ready():
            page.tell_settings(words.RESEARCH_OFF())
            self._show_scope_results(scope)
            return
        paths = scope.ready
        self._list_scope(scope, self._listed_paths(scope, paths))
        window._resumable_identification_paths = ()
        self._deep_afterwards = page.deep_afterwards
        # What this run finds may be new to deep research.
        page.deep_tried.difference_update(paths)
        self.start_identification_paths(paths, window._user_settings, from_research_page=True)
        self.refresh_research_results()

    def _listed_paths(self, scope: ResearchScope, started: tuple[Path, ...]) -> tuple[Path, ...]:
        """The tracks the page lists results for: every chosen or selected one, else the ones
        that start and the ones without a usable fingerprint."""

        if self._scope_kind == CHOSEN:
            return self._chosen_paths
        if self._scope_kind == SELECTED:
            return scope.paths
        return (*started, *scope.without, *scope.tags_only)

    def _list_scope(self, scope: ResearchScope, paths: tuple[Path, ...]) -> None:
        """The page's results are about these tracks of ``scope`` now."""

        self._window._research_paths = paths
        self._left_out = (paths, (scope.missing, scope.personal, scope.not_listed(paths)))

    def _show_scope_results(self, scope: ResearchScope) -> None:
        if self._scope_kind in {CHOSEN, SELECTED} and scope.paths:
            self._list_scope(scope, self._listed_paths(scope, ()))
        self.refresh_research_results()

    @Slot()
    def start_deep_research_workspace(self) -> None:
        """Deep research on every track the page was opened with."""

        self.start_deep_research(self._window._research_paths)

    @Slot(object)
    def start_deep_research(self, paths: tuple[Path, ...]) -> None:
        """Deep research on ``paths``: their names, tags, lengths
        and release dates."""

        window, page = self._window, self._window.research_workspace
        # 0.8.62: a paused research asks first: Continue from where it paused, or Start over.
        if not paths or not self._may_start():
            return
        page.tell("")
        if not window._deep_research_settings_ready():
            page.tell_settings(words.RESEARCH_OFF_DEEP())
            return
        if not set(paths) <= set(window._research_paths):
            # A folder's tracks, none with audio that could be fingerprinted.
            self._list_scope(self._scope or ResearchScope(), paths)
        # A track without a fingerprint has no length to compare: it is left out and listed.
        # One whose audio could not be fingerprinted has its length on record.
        scope = read_scope(window._session_factory, paths)
        ready = scope.ready + scope.tags_only
        page.deep_tried.update(set(paths).difference(ready))
        if not ready:
            self.refresh_research_results()
            return
        window._resumable_identification_paths = ()
        self._deep_afterwards = False
        self.start_identification_paths(
            ready, window._user_settings, mode="deep_research", from_research_page=True
        )
        self.refresh_research_results()

    @Slot(object)
    def fingerprint_and_research(self, paths: tuple[Path, ...]) -> None:
        """Process the page's tracks without a fingerprint: fingerprint, then research."""

        window = self._window
        if not paths or not self._may_start():
            return
        page = window.research_workspace
        page.tell("")
        if not (window._provider_settings_ready() and window._deep_research_settings_ready()):
            page.tell_settings(words.RESEARCH_OFF())
            return
        self._deep_afterwards = False
        if not set(paths) <= set(window._research_paths):
            # A folder's tracks, none with a fingerprint yet.
            self._list_scope(self._scope or ResearchScope(), paths)
        again = partial(self.fingerprint_and_research, paths)
        if self._server_takes("library.process", paths, again, follow=True):
            return
        processing = window.library_processing_controller
        processing.start_automatic_processing_from_inventory(paths, selected_scope=True)
        self._follow(processing.job, "library.process", paths)

    def _follow(self, job: WindowJob[Any], operation: str, paths: tuple[Path, ...]) -> None:
        if job.active():
            self._followed, self._followed_paths = job, paths
            self._followed_operation = operation
            self._window.research_workspace.begin_run(
                paths, subset=paths is not self._window._research_paths
            )
            job.bar = self._window.research_workspace.run_line
        self.refresh_research_results()
        self._window.research_workspace.refresh_job()

    def _followed_done(self, job: WindowJob[Any]) -> int:
        """How many of the followed job's tracks are done: a server names no track, only how
        many, in their order. Library processing counts steps, not tracks."""

        return job.progress.done if job.unit == "tracks" else 0

    @Slot()
    def _read_followed(self) -> None:
        """Read what the followed job did so far."""

        if (followed := self._following()) is not None:
            self._followed_finished(self._followed_paths[: self._followed_done(followed)])
        self.results.read_finished()

    def _followed_finished(self, paths: tuple[Path, ...]) -> None:
        page = self._window.research_workspace
        self.results.finished(paths)
        if self._followed_operation == "library.deep_research":
            page.deep_tried.update(paths)
        elif self._followed_operation == "library.process":
            page.print_tried.update(paths)

    def _server_takes(
        self,
        operation: str,
        paths: tuple[Path, ...],
        again: Callable[[], None],
        *,
        follow: bool,
    ) -> bool:
        """While this window only reads: the background server runs it, or the click asks
        whether to switch. ``follow``: the Research page shows the server's run."""

        menu = self._window.track_menu_controller
        runs = menu.server_runs
        busy = runs is not None and runs.job.active()
        if busy and menu.server_change_blocker("records") is not None:
            busy = False  # the server let go of the writer: the click asks instead
        if self._window.writer_lease_controller.server_click(words.RESEARCH_ACTION(), again):
            return True
        if not menu.run_selected_on_server(
            operation, paths, action=words.RESEARCH_ACTION(), retry=again
        ):
            return False
        runs = menu.server_runs
        if follow and busy:
            self._window.research_workspace.tell(words.RESEARCH_SERVER_BUSY())
        elif follow and runs is not None:
            self._follow(runs.job, operation, paths)
        return True

    @Slot()
    def _page_job_ended(self) -> None:
        """The page's job ended or paused: its tracks are counted again (a second click would
        have researched the same ones), and what another part's job found is read."""

        self._followed_job_ended()
        counted = self._scope
        if counted is not None and not self._start_when_read:
            self._scope = None
            self._read_research_scope(counted)

    def _tell_server_end(self) -> bool:
        """Say on the page that the background server's run failed or was cancelled."""

        runs = self._window.track_menu_controller.server_runs
        if runs is None or runs.job is not self._followed:
            return True
        page = self._window.research_workspace
        if runs.failure:
            failure = words.RESEARCH_SERVER_FAILED(error=error_sentence(runs.failure))
            page.tell(failure, "danger", stopped=True)
        elif runs.was_cancelled:
            page.tell(words.RESEARCH_CANCELLED())
        return not (runs.failure or runs.was_cancelled)

    def _followed_job_ended(self) -> None:
        """Read what the followed job found. This controller's own job does so itself."""

        followed = self._followed
        if followed is None or followed.active():
            return
        page, paths = self._window.research_workspace, self._followed_paths
        went_through = self._tell_server_end()
        progress = followed.progress
        done = progress.done if followed.unit == "tracks" else len(paths)
        # Library processing counts steps: a run that ended early did not go through each track.
        counted = followed.unit == "tracks" or (
            went_through and progress.done >= (progress.total or 0)
        )
        if followed.can_continue():
            self._read_followed()
            return
        if done and counted:
            page.set_finished(done, progress.elapsed_seconds())
        self._followed = None
        self._deep_waits = went_through and self._deep_afterwards and done >= len(paths)
        self._followed_finished(paths[:done])
        self.results.finished(paths)  # the others wait no longer
        self.results.read_finished()

    @Slot()
    def _go_on_with_deep_research(self) -> None:
        """Deep research on what the run could not place, when the page asked for it."""

        if not self._deep_waits or any(job.active() for job in self.research_jobs()):
            return
        self._deep_waits = self._deep_afterwards = False
        report = self._window.research_workspace.report
        unplaced = report.paths(
            ResearchState.UNPLACED, ResearchState.PARTLY, ResearchState.TAGS_ONLY
        )
        if unplaced:
            QTimer.singleShot(0, self, partial(self.start_deep_research, unplaced))

    @Slot(object)
    def _show_in_library(self, paths: tuple[Path, ...]) -> None:
        self._window.library_page.show_tracks_in_library(
            paths,
            words.RESEARCH_FACT_TRACKS(n=len(paths)),
            source=words.TOOLS_CATALOG_RESEARCH_NAME(),
        )

    @Slot(object)
    def _show_in_review(self, paths: tuple[Path, ...]) -> None:
        self._window.library_page.show_paths_in_review(paths, proposals_wait=True, research=True)

    @Slot()
    def open_research_selected(self) -> None:
        selected = self._window.library_actions_controller.selected_inventory_paths()
        if not selected:
            return
        self.open_research_for_paths(selected)

    def open_research_for_paths(self, paths: tuple[Path, ...], *, start: bool = True) -> None:
        """The research flow for exact tracks (the Library selection, an album's tracks)."""

        if not paths:
            return
        self._open_with(tuple(paths))
        if not start:
            self._window.tools_wiring.show_research_page(
                Workspace(self._window.navigation.currentRow())
            )
            return
        self._start_when_read = True  # the start below counts the tracks
        self._window.tools_wiring.show_research_page(self._research_origin())
        QTimer.singleShot(0, self.start_research_workspace)

    @Slot()
    def open_deep_research_selected(self) -> None:
        selected = self._window.library_actions_controller.selected_inventory_paths()
        if not selected:
            return
        self.open_deep_research_for_paths(selected)

    def open_deep_research_for_paths(self, paths: tuple[Path, ...]) -> None:
        """Deep Research for exact tracks."""

        if not paths:
            return
        self._open_with(tuple(paths))
        self._window.tools_wiring.show_research_page(self._research_origin())
        QTimer.singleShot(0, self.start_deep_research_workspace)

    def _open_with(self, paths: tuple[Path, ...]) -> None:
        """The page is about these tracks now."""

        self._window._research_paths = self._chosen_paths = paths
        self._scope_kind, self._scope_folder, self._scope = CHOSEN, None, None
        page = self._window.research_workspace
        page.tell("")
        page.deep_tried.clear()
        page.print_tried.clear()
        page.set_pending_tracks(paths)

    def _research_origin(self) -> Workspace:
        if self._window.workspace_stack.currentIndex() == Workspace.REVIEW:
            return Workspace.REVIEW
        return Workspace.LIBRARY

    def _waiting_tracks(self) -> Waiting:
        """0.9.8: the tracks research has not reached yet (running or paused): they read
        Pending, not Unresolved, until it does. What says so is taken now; the set (it can be a
        whole library) is made by the thread that reads the tracks."""

        left = self._window._resumable_identification_paths
        running = self._identification_paths if self.job.active() else ()
        done = frozenset(self._identification_completed_paths)
        if (followed := self._following()) is not None:
            left += self._followed_paths[self._followed_done(followed) :]

        def waiting() -> frozenset[Path]:
            return frozenset(left).union(path for path in running if path not in done)

        return waiting

    def refresh_research_results(self) -> None:
        """Read how all the page's tracks stand (off the GUI thread)."""

        paths, left_out = self._left_out
        ours = paths is self._window._research_paths
        self._window.research_workspace.left_out = left_out if ours else (0, 0, 0)
        self.results.refresh()

    def read_finished_tracks(self) -> None:
        """Read how the tracks this window's research finished stand (0.9.9)."""

        self.results.read_finished()

    @Slot(str)
    def open_research_proposal(self, path_text: str) -> None:
        self._window.navigation.setCurrentRow(Workspace.REVIEW)
        if (
            self._window.review_queue_controller.select_review_path(Path(path_text))
            and self._window.review_page.lookup_cover_art_button.isEnabled()
        ):
            QTimer.singleShot(
                0, self._window.artwork_lookup_controller.lookup_selected_cover_art_metadata
            )

    @Slot()
    def start_identification_selected(self) -> None:
        """Capture selected ready fingerprints and identify them outside the GUI thread (0.8.62:
        a paused research asks first: Continue from where it paused, or Start over)."""
        if self._window._reject_start_while_busy():
            return
        if not guard_start(self._window, self.job):
            return
        # 0.8.34: every row of the filter while Select all holds them (counted, not walked).
        actions = self._window.library_actions_controller
        paths = actions.selected_inventory_paths()
        if not paths:
            self._window.status_label.setText("Select at least one inventory row to identify")
            return
        if not actions.inventory_selection_fingerprinted():
            self._window.status_label.setText(
                "Fingerprint every selected file before identification"
            )
            return
        if not self._window._provider_settings_ready():
            self._window.status_label.setText("Configure online providers before identification")
            self._window.status_label.setToolTip(
                "Enable online lookup, AcoustID, MusicBrainz, and a keyring credential reference."
            )
            return
        self._window._resumable_identification_paths = ()
        self.start_identification_paths(paths, self._window._user_settings)

    def start_identification_paths(
        self,
        paths: tuple[Path, ...],
        settings_snapshot: UserSettings,
        *,
        mode: Literal["identification", "deep_research"] = "identification",
        carried: bool = False,
        from_research_page: bool = False,
    ) -> None:
        """Start one bounded identification activity over an immutable path snapshot
        (``carried``: Continue after a Pause, so progress goes on over the whole scope)."""

        if not paths:
            return
        operation = "library.deep_research" if mode == "deep_research" else "library.identify"

        def again() -> None:
            self.start_identification_paths(
                paths, settings_snapshot, mode=mode, from_research_page=from_research_page
            )

        if self._server_takes(operation, paths, again, follow=from_research_page):
            return
        if from_research_page and (followed := self._following()) and not followed.active():
            # The page is about this run now; the paused one stays on Home and in the track menu.
            self._followed, self._followed_paths = None, ()
        if not carried:
            self._run_paths = self._window._research_paths if from_research_page else paths
            self.job.bar = self._window.research_workspace.run_line if from_research_page else None
            self._from_page = from_research_page
            self.results.left_out = {}
            self._window.research_workspace.begin_run(
                paths, subset=mode == "deep_research" and paths is not self._run_paths
            )
        self._identification_mode = mode
        activity_name = "Deep Research" if mode == "deep_research" else "Identification"
        self._identification_paths = paths
        self._identification_completed_paths = set()
        self._identification_workflow_operation_id = uuid4().hex
        self._window._record_workflow_activity(
            operation_kind="research",
            event_type="STARTED",
            source_path=self._identification_activity_scope(),
            message=f"{activity_name} started for {plural(len(paths), 'selected Library file')}.",
            operation_id=self._identification_workflow_operation_id,
        )
        self._window._identification_pause_requested = False
        self._identification_current_path = None
        self._identification_current_index = 0
        self._identification_total = len(paths)
        self._identification_started_at = time.monotonic()
        self.job.cancellation = ScanCancellationToken()
        self.job.label = "Deep research" if mode == "deep_research" else "Researching"
        self.job.unit = "tracks"
        self.job.begin(len(paths), carried=carried)
        self.job.thread = QThread(self._window)
        self.job.worker = IdentificationWorker(
            lambda: (
                self._window._deep_research_service_factory(settings_snapshot)
                if mode == "deep_research"
                else self._window._identification_service_factory(settings_snapshot)
            ),
            paths,
            self.job.cancellation,
            maximum_parallel_tracks=3,
        )
        self.job.worker.moveToThread(self.job.thread)
        self.job.worker.file_started.connect(self._on_identification_file_started)
        self.job.worker.stage.connect(self._on_identification_stage)
        self.job.worker.left_out.connect(self._on_track_left_out)
        self.job.worker.progress.connect(self._on_identification_progress)
        self.job.worker.finished.connect(self._on_identification_finished)
        self.job.worker.failed.connect(self._on_identification_failed)
        self.job.worker.finished.connect(self.job.thread.quit)
        self.job.worker.failed.connect(self.job.thread.quit)
        self.job.worker.finished.connect(self.job.worker.deleteLater)
        self.job.worker.failed.connect(self.job.worker.deleteLater)
        self.job.thread.finished.connect(self._on_identification_thread_finished)
        self.job.thread.finished.connect(self.job.thread.deleteLater)
        self._window.library_page.fingerprint_button.setEnabled(False)
        self._window.library_page.identify_button.setEnabled(False)
        self._window.library_page.scan_button.setEnabled(False)
        self._window._configure_cancel_action(fingerprinting=False, identifying=True)
        self._window.cancel_button.setEnabled(True)
        self._window.progress_bar.setRange(0, len(paths))
        self._window.progress_bar.setValue(0)
        self._window.progress_bar.show()
        initial_eta = measured_time_left(self.job.progress)
        self._window.status_label.setText(
            f"{activity_name} 0 of {len(paths)} selected files · {initial_eta}"
        )
        self._window.library_workspace.set_identification_activity(
            f"Preparing {plural(len(paths), 'selected file')} for provider research...",
            active=True,
        )
        self._identification_elapsed_timer.start()
        thread_lifetime.start_worker(self.job.thread, self.job.worker)
        self._window.research_workspace.refresh_job()

    @Slot(int, int, str)
    def _on_identification_file_started(self, index: int, total: int, path_text: str) -> None:
        self._identification_current_index = index
        self._identification_total = total
        self._identification_current_path = Path(path_text)
        self._window.research_workspace.current_song = self._identification_current_path.name
        self._window._identification_active_paths.add(self._identification_current_path.absolute())
        self._identification_current_stage = "Preparing provider lookup"
        self._window.inventory_model.set_live_stage(
            self._identification_current_path, column=6, label="Identifying…"
        )
        self._update_identification_elapsed()

    @Slot(int, int, str, str)
    def _on_identification_stage(self, index: int, total: int, path_text: str, stage: str) -> None:
        self._identification_current_index = index
        self._identification_total = total
        self._identification_current_path = Path(path_text)
        self._identification_current_stage = " ".join(stage.split())[:180]
        label = "Deep Research…" if self._identification_mode == "deep_research" else "Researching…"
        self._window.inventory_model.set_live_stage(
            self._identification_current_path, column=6, label=label
        )
        if self._window._review_research_purpose is not None:
            self._window.review_page.review_action_status.setText(
                f"Album recheck {index} of {total} · {self._identification_current_stage}"
            )
        self._update_identification_elapsed()

    @Slot(str, str)
    def _on_track_left_out(self, path_text: str, reason: str) -> None:
        """Research could not go through this track: its row on the page says why."""

        self.results.left_out[Path(path_text)] = error_sentence(reason)

    @Slot(int, int, str)
    def _on_identification_progress(self, completed: int, total: int, path_text: str) -> None:
        self._window.progress_bar.setValue(completed)
        self.job.advance(completed, total)
        path = Path(path_text)
        self._window._identification_active_paths.discard(path.absolute())
        self._identification_completed_paths.add(path)
        self.results.finished((path,))
        if self._identification_mode == "deep_research":
            self._window.research_workspace.deep_tried.add(path)
        self._window._queue_live_list_refresh(path, review=True, research=True)
        eta = measured_time_left(self.job.progress)
        activity_name = (
            "Deep Research" if self._identification_mode == "deep_research" else "Identifying"
        )
        say_progress(
            self._window.status_label,
            f"{activity_name} {completed} of {total} · {Path(path_text).name} · {eta}",
        )
        if self._window._review_research_purpose is not None:
            self._window.review_page.review_action_status.setText(
                f"Album recheck {completed} of {total} complete · {eta}"
            )

    @Slot(int, int, int, int, int, str)
    def _on_identification_finished(
        self,
        review_candidates: int,
        current_matches: int,
        unresolved: int,
        blocked: int,
        failed: int,
        termination: str,
    ) -> None:
        activity_name = (
            "Deep Research" if self._identification_mode == "deep_research" else "Identification"
        )
        cancelled = self.job.cancel_requested
        prefix = {
            "cancelled": f"{activity_name} cancelled" if cancelled else f"{activity_name} paused",
            "stopped": f"{activity_name} cancelled" if cancelled else f"{activity_name} paused",
        }.get(termination, f"{activity_name} complete")
        outcome = research_outcome(review_candidates, current_matches, unresolved, blocked, failed)
        message = f"{prefix} · {outcome}"
        # 0.9.10: the lookups were switched off while the run was on its way.
        switched_off = getattr(self.job.worker, "stopped_because", "").partition(". ")[0]
        if switched_off:
            message = f"{message}. {switched_off}."
        review_research_completed = self._window._review_research_purpose is not None
        self._window._review_research_purpose = None
        self._window.status_label.setText(message)
        self._window.status_label.setToolTip("")
        self._identification_elapsed_timer.stop()
        self._tell_research_end(
            cancelled=cancelled,
            failed=failed + blocked,
            termination=termination,
            switched_off=switched_off,
        )
        # 0.8.61: a Cancel leaves nothing to continue; a Pause keeps the files left.
        self._window._resumable_identification_paths = (
            ()
            if cancelled
            else tuple(
                path
                for path in self._identification_paths
                if path not in self._identification_completed_paths
            )
        )
        # 0.8.62: on disk too, so a Pause (or closing the window) survives a restart.
        self._keep_remaining()
        event_type: Literal["COMPLETED", "CANCELLED"] = (
            "COMPLETED" if termination == "completed" else "CANCELLED"
        )
        self._window._record_workflow_activity(
            operation_kind="research",
            event_type=event_type,
            source_path=self._identification_activity_scope(),
            message=message,
            operation_id=self._identification_workflow_operation_id,
        )
        self._identification_workflow_operation_id = None
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        if review_research_completed:
            self._window.review_page.review_action_status.setText(
                f"{message} · Review the refreshed proposal before approval."
            )
            self._window.review_page.review_action_status.setToolTip("")
        self._window.progress_bar.hide()
        self._window._configure_cancel_action(fingerprinting=False)
        self._window.cancel_button.setEnabled(False)
        remaining = len(self._window._resumable_identification_paths)
        self._window.library_workspace.set_identification_activity(
            (
                f"{plural(remaining, 'file')} {'remains' if remaining == 1 else 'remain'}; "
                "completed results are saved."
                if self._window._resumable_identification_paths
                else message
            ),
            active=False,
            resumable=bool(self._window._resumable_identification_paths),
        )

    def _tell_research_end(
        self, *, cancelled: bool, failed: int, termination: str, switched_off: str = ""
    ) -> None:
        """What the Research page says about its run that ended or paused."""

        if not self._from_page:
            return
        page = self._window.research_workspace
        done = len(self._identification_completed_paths)
        if progress := self.job.progress.done:
            page.set_finished(progress, self.job.progress.elapsed_seconds())
        self._deep_waits = (
            termination == "completed"
            and self._deep_afterwards
            and self._identification_mode == "identification"
        )
        if cancelled:
            self._deep_afterwards = False
            page.tell(words.RESEARCH_CANCELLED())
        elif switched_off:
            off = (
                str(words.FOLDER_ART_LOOK_UP_OFF())
                if LOOKUPS_OFF_NOW.startswith(switched_off)
                else f"{switched_off}."
            )
            page.tell_settings(words.RESEARCH_FAILED(error=off), stopped=True)
        elif failed and failed == done:
            # Not one track got an answer: the source is off or unreachable. A track that lost its
            # fingerprint or its file meanwhile says nothing about the sources; the list has it.
            first = tuple(islice(self._identification_completed_paths, CHUNK))
            tracks = read_tracks(
                self._window._session_factory, first, left_out=self.results.left_out
            )
            reason = next((track.detail for track in tracks if track.state not in LEFT_OUT), None)
            if reason is not None:
                failure = words.RESEARCH_ALL_FAILED(error=error_sentence(reason))
                page.tell_settings(failure, "danger", stopped=True)

    @Slot(str)
    def _on_identification_failed(self, message: str) -> None:
        detail = safe_status_error(message)
        activity_name = (
            "Deep Research" if self._identification_mode == "deep_research" else "Identification"
        )
        review_research_failed = self._window._review_research_purpose is not None
        self._window._review_research_purpose = None
        self.job.notify_failure(self._window)
        self._window.status_label.setText(f"{activity_name} job failed")
        self._window.status_label.setToolTip(detail)
        self._deep_afterwards = False
        if self._from_page:
            self._window.research_workspace.tell(
                words.RESEARCH_FAILED(error=error_sentence(detail)), "danger", stopped=True
            )
        self._identification_elapsed_timer.stop()
        self._window._resumable_identification_paths = tuple(
            path
            for path in self._identification_paths
            if path not in self._identification_completed_paths
        )
        self._keep_remaining()
        self._window._record_workflow_activity(
            operation_kind="research",
            event_type="FAILED",
            source_path=self._identification_activity_scope(),
            message=f"{activity_name} failed after preserving completed results: {detail}",
            operation_id=self._identification_workflow_operation_id,
        )
        self._identification_workflow_operation_id = None
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        if review_research_failed:
            self._window.review_page.review_action_status.setText(
                "Album recheck failed · current tags remain unchanged; use the error details "
                "below, then retry."
            )
            self._window.review_page.review_action_status.setToolTip(detail)
        self._window.progress_bar.hide()
        self._window._configure_cancel_action(fingerprinting=False)
        self._window.cancel_button.setEnabled(False)
        self._window.library_workspace.set_identification_activity(
            f"{activity_name} failed; "
            f"{plural(len(self._window._resumable_identification_paths), 'file')} may resume.",
            active=False,
            resumable=bool(self._window._resumable_identification_paths),
        )

    def _identification_activity_scope(self) -> str:
        if len(self._identification_paths) == 1:
            return str(self._identification_paths[0])
        return f"{len(self._identification_paths)} selected Library files"

    def _panel_job(self) -> WindowJob[Any] | None:
        """The job the Library's research panel controls: library processing, else this one."""

        processing = self._window.library_processing_controller.job
        if processing.active() or processing.cancellation is not None:
            return processing
        return self.job if self.job.active() or self.job.cancellation is not None else None

    def _cancel_target(self) -> WindowJob[Any] | None:
        """The job the panel's Cancel ends: a running one, else one paused with its work."""

        job = self._panel_job()
        if job is not None:
            return job
        processing = self._window.library_processing_controller.job
        for candidate in (processing, self.job):
            if candidate.can_cancel():
                return candidate
        if self._window._resumable_library_processing_paths:
            return processing
        return self.job if self._window._resumable_identification_paths else None

    @Slot()
    def toggle_identification_pause(self) -> None:
        """The panel's Pause, or Continue while paused (the shared job controls)."""

        job = self._panel_job()
        if job is None:
            return
        if job.state in {"paused", "pausing"}:
            job.continue_()
        else:
            job.pause()

    @Slot()
    def stop_identification_after_current(self) -> None:
        """0.8.61: Stop is Pause: end after the current file; what is done stays saved and
        Continue does the rest."""

        job = self._panel_job()
        if job is not None and not job.pause():
            job.stop()

    @Slot()
    def cancel_identification(self) -> None:
        """The panel's Cancel (0.8.61): ask first, then end after the current file and forget
        the files left (a paused research at once); completed results stay saved."""

        job = self._cancel_target()
        if job is None:
            return
        if job.can_cancel():
            cancel_after_asking(self._window, job)
            return
        # Paused before this window's job knew of it (a checkpoint restored at start-up).
        processing = self._window.library_processing_controller
        name = "Processing the library" if job is processing.job else "Research"
        if confirm_cancel(self._window, name, paused=True):
            if job is processing.job:
                processing.discard_checkpoint()
            else:
                self._discard_remaining()

    @Slot()
    def resume_identification(self) -> None:
        if self._window._reject_start_while_busy():
            return
        if self._window._resumable_library_processing_paths:
            paths = self._window._resumable_library_processing_paths
            selected_scope = self._window._resumable_library_processing_selected_scope
            completed_units = self._window._resumable_library_processing_completed_units
            stage = self._window._resumable_library_processing_stage
            self._window._resumable_library_processing_paths = ()
            self._window._resumable_library_processing_selected_scope = False
            self._window._resumable_library_processing_completed_units = 0
            self._window._resumable_library_processing_stage = "Preparing"
            self._window.library_processing_controller.start_automatic_processing_from_inventory(
                paths,
                selected_scope=selected_scope,
                resume_completed_units=completed_units,
                resume_stage=stage,
            )
            return
        self._resume_identification_paths()

    def _resume_identification_paths(self) -> None:
        if not self._window._resumable_identification_paths:
            return
        settings_ready = (
            self._window._deep_research_settings_ready()
            if self._identification_mode == "deep_research"
            else self._window._provider_settings_ready()
        )
        if not settings_ready:
            self._window.status_label.setText("Configure online providers before resuming research")
            if self._from_page:
                self._window.research_workspace.tell_settings(words.RESEARCH_OFF())
            return
        paths = self._window._resumable_identification_paths
        self._window._resumable_identification_paths = ()
        other_list = self._from_page and self._window._research_paths is not self._run_paths
        if other_list:
            self._window._research_paths = self._run_paths  # the page is about this run again
        self.start_identification_paths(
            paths,
            self._window._user_settings,
            mode=self._identification_mode,
            carried=True,
            from_research_page=self._from_page,
        )
        if other_list:
            self.refresh_research_results()

    @Slot()
    def _update_identification_elapsed(self) -> None:
        if self.job.thread is None or self._identification_current_path is None:
            return
        elapsed = max(0, round(time.monotonic() - self._identification_started_at))
        minutes, seconds = divmod(elapsed, 60)
        eta = measured_time_left(self.job.progress)
        activity_name = (
            "Deep Research" if self._identification_mode == "deep_research" else "Identifying"
        )
        status = (
            f"{activity_name} {self._identification_current_index} of "
            f"{self._identification_total}: "
            f"{self._identification_current_path.name} - {self._identification_current_stage} "
            f"({minutes}:{seconds:02d} elapsed · {eta})"
        )
        self._window.status_label.setText(status)
        self._window.library_workspace.set_identification_activity(
            status,
            active=True,
            paused=self._window._identification_pause_requested,
        )

    @Slot()
    def _on_identification_thread_finished(self) -> None:
        close_after_job = self._window._close_after_scan
        assistant_paths, self._window.assistant_hooks._assistant_research_paths = (
            self._window.assistant_hooks._assistant_research_paths,
            (),
        )
        cancelled = self.job.cancel_requested
        self.job.release()
        if cancelled:
            self.refresh_research_results()  # the tracks left wait no longer
        else:
            self.read_finished_tracks()
        self._window.research_workspace.refresh_job()
        self._window._identification_pause_requested = False
        self._identification_current_path = None
        self._window._identification_active_paths.clear()
        self._window._close_after_scan = False
        if close_after_job:
            self._window.close()
        else:
            self._window.library_actions_controller.update_library_actions()
            self._window.review_selection_controller.update_review_decision_actions()
            if assistant_paths:
                self._window.assistant.research_finished(assistant_paths)
