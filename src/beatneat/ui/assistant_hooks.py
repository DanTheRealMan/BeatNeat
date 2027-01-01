"""The Assistant panel's hooks into the window: its context, research and Show in Library.

``AssistantHooks`` is the window's side of the Assistant (``ui/assistant_controller.py``, which
stays on the window as ``window.assistant``): it gives the panel its host (``assistant_host``:
the database, the settings, the automation service), tells it the context (the workspace, the
selected tracks, the Review filter), toggles the panel, checks and starts the Deep Research a
plan proposes (the window's own identification job, after the user's click), and shows the
tracks or the search a reply names in Library or Review through a temporary filter. The
Assistant reads and proposes; nothing here writes a file.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Slot
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.application.assistant_tools import (
    AssistantContext,
    AssistantRefusal,
    ChangePreview,
    ContextTrack,
    DuplicateReauditPreview,
    GenreRepairPreview,
    ProposalCheck,
    ProposalOutcome,
    ProposalRequest,
    ReviewCoverPreview,
)
from beatneat.application.fingerprint_service import has_unavailable_fingerprint_anchor
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.domain.library import InventoryFilter
from beatneat.domain.pipeline import FingerprintState, ReviewState
from beatneat.ui.action_availability import waits_for
from beatneat.ui.assistant_controller import AssistantHost
from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
from beatneat.ui.navigation_map import NAV_ENTRIES, Workspace
from beatneat.ui.window_controller import WindowController

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.ui.main_window import MainWindow


class AssistantHooks(WindowController):
    """The window's side of the Assistant panel: context, research and Show in Library."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # The Assistant: the tracks its running Deep Research works on (the window's own
        # identification job), and the tracks a "Show in Library" link shows.
        self._assistant_research_paths: tuple[str, ...] = ()
        self._cover_service: AutomationService | None = None

    def assistant_host(self) -> AssistantHost:
        """What the window lends the Assistant (ui/assistant_controller.py)."""

        return AssistantHost(
            settings=lambda: self._window._user_settings,
            safe_mode=lambda: self._window._safe_mode,
            context=self.assistant_context,
            # Called on the Assistant's worker thread: the reads go through the shared service.
            reads=lambda: self._window._create_ui_automation_service().invoke,
            check_research=self.check_assistant_research,
            start_research=self.start_assistant_research,
            waiting_in_review=self.assistant_waiting_in_review,
            show_tracks=self.show_assistant_tracks_in_library,
            library_search=self.show_assistant_search_in_library,
            review_tracks=self.review_assistant_tracks,
            open_workspace=self.open_assistant_workspace,
            open_settings=lambda: self._window._open_documented_setting(
                "providers", "assistantProviderComboBox"
            ),
            setting_labels={reference.field: reference.topic for reference in SETTINGS_REFERENCE},
            confirm_apply=self._window.review_apply_controller.start_assistant_apply,
            preview_apply=self._preview_assistant_apply,
            preview_genres=self._preview_assistant_genres,
            preview_cover=self._preview_assistant_cover,
            preview_swaps=self._preview_assistant_swaps,
            confirm_change=self._confirm_assistant_change,
        )

    def _preview_assistant_apply(self, path: Path, candidate_id: str) -> dict[str, Any]:
        preview = self._window._create_ui_automation_service().preview_review_apply(
            path,
            candidate_id,
            lock_filename=True,
            path_update_mode="keep_current",
        )
        planned = preview.get("repairs")
        if isinstance(planned, dict) and (planned.get("steps") or planned.get("skipped")):
            # 0.8.61: a damaged file is repaired or skipped only through Review's own Apply.
            raise AssistantRefusal(
                "This file is damaged. Apply it from Review, which shows its repair or why it is "
                "skipped before anything changes."
            )
        return preview

    def _preview_assistant_genres(self, paths: tuple[Path, ...]) -> GenreRepairPreview:
        service = self._window._create_ui_automation_service()
        document = service.preview_genre_repair(paths=paths, records_only=True)
        return GenreRepairPreview(paths, document)

    def _assistant_cover_service(self) -> AutomationService:
        if self._cover_service is None:
            self._cover_service = self._window._create_ui_automation_service()
        return self._cover_service

    def _preview_assistant_cover(self, path: Path) -> ReviewCoverPreview:
        from beatneat.ui.reviewer_decisions import cover_decision_prefill

        choice = cover_decision_prefill(self._window._session_factory, path)
        if choice is None or not choice.sha256 or not choice.decision_id:
            raise AssistantRefusal("Save a verified cover decision for this track in Review first.")
        settings = self._window._user_settings
        if choice.image_url and not settings.online_lookup_enabled:
            raise AssistantRefusal(
                "Online lookup must be enabled to preview this reviewed image URL."
            )
        service = self._assistant_cover_service()
        document = service.preview_cover_only(
            path,
            scope="exact",
            image_path=choice.image_path,
            image_url=choice.image_url,
            sha256=choice.sha256,
            allow_small=choice.allow_small,
            representative_kind=choice.representative_kind,
            allow_source_repair=False,
        )
        reviewer = document.get("reviewer_image") or {}
        confirmation = document.get("confirmation_id")
        if (
            not isinstance(confirmation, str)
            or document.get("scope") != "exact"
            or [normalize_path(Path(value)) for value in document.get("cohort_paths", ())]
            != [normalize_path(path)]
            or reviewer.get("sha256") != choice.sha256
        ):
            raise AssistantRefusal("The preview did not match the saved cover and the named file.")
        image = service.held_artwork_plan_image(confirmation)
        if image is None:
            raise AssistantRefusal("The window could not display the verified cover.")
        return ReviewCoverPreview(path, document, bytes(image.data), choice.decision_id)

    def _preview_assistant_swaps(self, keys: tuple[str, ...]) -> DuplicateReauditPreview:
        document = self._window._create_ui_automation_service().preview_duplicates_reaudit(
            approved=True, group_keys=keys
        )
        return DuplicateReauditPreview(document)

    def _assistant_write_blocker(self, paths: tuple[Path, ...], *, ask: bool) -> str | None:
        """Why the Assistant's change may not be written now. 0.9.7 (owner ruling): at the
        click that applies it (``ask``) a read-only refusal also asks whether to switch this
        window to writing; so do the re-checks at its confirmations' clicks."""

        window = self._window
        if window._safe_mode:
            return "Safe Mode does not permit media-file changes."
        if window._has_active_job(ignore_cover_discovery=True):
            job = window._blocking_job_key(ignore_cover_discovery=True)
            return waits_for(job or "the active job")
        if paths and window._background_processing_conflicts(paths):
            return "Wait for the background task working on these files to finish."
        refusal: list[str] = []
        if window.writer_lease_controller.change_refused(
            refusal.append, action="apply the Assistant's change", ask=ask
        ):
            return refusal[0]
        return None

    def _confirm_assistant_change(self, preview: ChangePreview) -> bool:
        if isinstance(preview, GenreRepairPreview):
            paths = preview.paths
        elif isinstance(preview, ReviewCoverPreview):
            paths = (preview.path,)
        else:
            paths = tuple(
                Path(copy["path"])
                for group in preview.document["items"]
                for copy in (*group["keep"], *group["recycle"])
            )

        def blocker() -> str | None:
            # Checked again at the confirming dialog's own click: it asks there too.
            return self._assistant_write_blocker(paths, ask=True)

        if reason := self._assistant_write_blocker(paths, ask=True):
            self._window.assistant_panel.show_banner(reason)
            return False
        if isinstance(preview, GenreRepairPreview):
            return self._window.tools_wiring.show_genres_page().confirm_preview(
                preview.document,
                exact_paths=True,
                synchronize_plex=False,
                write_blocker=blocker,
            )
        if isinstance(preview, ReviewCoverPreview):
            return self._open_assistant_cover(preview)
        return self._window.shell.review_duplicate_preview(preview.document, blocker)

    def _open_assistant_cover(self, preview: ReviewCoverPreview) -> bool:
        from beatneat.ui.cover_only_dialog import CoverOnlyTrack
        from beatneat.ui.reviewer_decisions import cover_decision_prefill

        service = self._assistant_cover_service()

        def prepared_check() -> str | None:
            if service.held_artwork_plan_image(preview.document["confirmation_id"]) is None:
                return "The reviewed cover preview expired. Prepare a new preview."
            current = cover_decision_prefill(self._window._session_factory, preview.path)
            if current is None or current.decision_id != preview.decision_id:
                return "The reviewed cover changed. Prepare a new preview."
            return None

        if reason := self._assistant_write_blocker((preview.path,), ask=True):
            self._window.assistant_panel.show_banner(reason)
            return False
        self._window.reviewer_decisions_controller.open_cover_tool(
            paths=(preview.path,),
            anchor=CoverOnlyTrack(preview.path),
            blocker=lambda paths: self._assistant_write_blocker(tuple(paths), ask=True),
            prepared=(service, preview.document, preview.image),
            prepared_check=prepared_check,
            origin=Workspace(self._window.navigation.currentRow()),
        )
        return True

    @Slot()
    def toggle_assistant(self) -> None:
        """The top bar's Assistant button and Ctrl+Shift+A: open or close the panel."""

        if self._window.assistant_panel.isHidden():
            focus = QApplication.focusWidget()
            own = focus if focus is not None and focus.window() is self._window else None
            self._window.assistant.open(return_focus=own)
        else:
            self._window.assistant_panel.close_panel()
        self._window.top_bar.assistant_button.setChecked(
            not self._window.assistant_panel.isHidden()
        )

    def ask_about_help(self, about: str, return_focus: QWidget | None = None) -> bool:
        """Help's "Ask the Assistant" (0.8.59): the Assistant opens in Help's place with the
        question started as "About <topic>: " (unless one is being typed). Nothing is sent
        until the user presses Send."""

        window = self._window
        assistant = getattr(window, "assistant", None)
        if assistant is None or not assistant.available:
            return False
        assistant.open(return_focus=return_focus)
        panel = window.assistant_panel
        window.top_bar.assistant_button.setChecked(not panel.isHidden())
        if panel.isHidden():
            return False
        if not panel.input.toPlainText().strip():
            panel.input.setPlainText(f"About {about}: ")
            panel.input.moveCursor(QTextCursor.MoveOperation.End)
        panel.input.setFocus()
        return True

    def assistant_available(self) -> bool:
        """Whether the window offers the Assistant now (Help offers it only then)."""

        assistant = getattr(self._window, "assistant", None)
        return bool(assistant is not None and assistant.available)

    @Slot(int)
    def assistant_context_changed(self, _index: int = -1) -> None:
        if hasattr(self._window, "assistant"):
            self._window.assistant.context_changed()

    @Slot()
    def assistant_selection_changed(self, *_changes: object) -> None:
        if hasattr(self._window, "assistant") and not self._window.assistant_panel.isHidden():
            self._window.assistant.context_changed()

    def assistant_key_changed(self) -> None:
        """A key was stored or removed in Settings: the next question uses the new one."""

        if hasattr(self._window, "assistant"):
            self._window.assistant.new_chat()
            self._window.assistant.refresh()

    def assistant_context(self) -> AssistantContext:
        """What the Assistant sees: the workspace and the tracks selected in it."""

        workspace = self._window.navigation_controller.current_workspace()
        labels = {entry.workspace: entry.label for entry in NAV_ENTRIES}
        label = labels.get(workspace, workspace.name.title())
        tracks: list[ContextTrack] = []
        if workspace == Workspace.LIBRARY:
            # 0.8.34: the first 500 selected rows, read from the selection's ranges.
            for record in self._window.library_actions_controller.selected_inventory_records(500):
                tracks.append(
                    ContextTrack(
                        str(record.path),
                        title=record.title,
                        artist=record.artist,
                        album=record.album,
                        album_artist=record.album_artist,
                        year=record.year,
                        genre=record.genre,
                    )
                )
        elif workspace == Workspace.REVIEW:
            # 0.8.62: the first 500 selected rows, read from the selection's ranges.
            spans = self._window.review_selection_controller.selection_spans()
            for row in spans.rows(500):
                try:
                    item = self._window.review_queue_controller.review_item_at_row(row)
                except IndexError:
                    continue
                tracks.append(
                    ContextTrack(
                        str(item.path),
                        title=item.current_title,
                        artist=item.current_artist,
                        album=item.current_album,
                        album_artist=item.current_album_artist,
                        genre=item.current_genre,
                    )
                )
        return AssistantContext(label, tuple(tracks))

    def assistant_research_plan(
        self, request: ProposalRequest
    ) -> tuple[str | None, tuple[Path, ...]]:
        """Why the Assistant's offer of Deep Research cannot start now (``None``: it can), and
        the tracks it would research (those with a current fingerprint)."""

        if self._window._safe_mode:
            return "Safe Mode is on: no research can start.", ()
        if self._window.database_writer_state != "ready":
            return (
                "This window is read-only (another process writes the database), so research "
                "cannot store proposals here.",
                (),
            )
        if self._window._has_active_job():
            return "Another job is running in the window; try again when it has finished.", ()
        if not self._window._deep_research_settings_ready():
            return (
                "Deep Research needs Network privacy (online lookup) and MusicBrainz on in "
                "Settings > Identification and research.",
                (),
            )
        eligible: list[Path] = []
        with self._window._session_factory() as session:
            repository = InventoryRepository(session)
            for path_text in request.paths:
                record = repository.get_by_path(Path(path_text))
                if record is None:
                    continue
                if record.fingerprint_state is FingerprintState.READY or (
                    has_unavailable_fingerprint_anchor(record)
                ):
                    eligible.append(record.path)
        if not eligible:
            return (
                "None of these tracks has a current fingerprint, which Deep Research needs. "
                "Fingerprint them in Library first.",
                (),
            )
        return None, tuple(eligible)

    def check_assistant_research(self, request: ProposalRequest) -> ProposalCheck:
        """Whether the Assistant may offer Deep Research of these tracks (nothing starts)."""

        refusal, eligible = self.assistant_research_plan(request)
        if refusal is not None:
            return ProposalCheck(False, refusal)
        skipped = len(request.paths) - len(eligible)
        note = (
            f"{skipped:,} of the tracks have no current fingerprint and would be left out."
            if skipped
            else ""
        )
        return ProposalCheck(True, note, len(eligible))

    def start_assistant_research(self, request: ProposalRequest) -> ProposalOutcome:
        """The user clicked Start Deep Research on the Assistant's offer: check again (the
        window may have changed since the offer), then start the window's normal Deep Research
        of exactly those tracks."""

        refusal, eligible = self.assistant_research_plan(request)
        if refusal is not None:
            return ProposalOutcome(False, refusal)
        # 0.8.62 (round 2): a paused research asks first (Continue from N of M, or Start over),
        # as every other way to start one does.
        asked = self._window.identification_controller.ask_before_starting()
        if asked == "continued":
            return ProposalOutcome(
                False,
                "Not started: the paused research continues instead. Offer it again once that "
                "research ends.",
            )
        if asked == "not_now":
            return ProposalOutcome(
                False,
                "Not started: a research is paused. Continue it or choose Start over, then "
                "offer it again.",
            )
        skipped = len(request.paths) - len(eligible)
        self._window._resumable_identification_paths = ()
        self._window.identification_controller.start_identification_paths(
            tuple(eligible), self._window._user_settings, mode="deep_research"
        )
        self._assistant_research_paths = tuple(str(path) for path in eligible)
        note = f" {skipped:,} without a current fingerprint were left out." if skipped else ""
        return ProposalOutcome(
            True,
            f"Deep Research started for {len(eligible):,} tracks.{note} Its results become "
            "proposals in Review as each track finishes; nothing is written until the user "
            "approves and applies them.",
        )

    def assistant_waiting_in_review(self, paths: tuple[str, ...]) -> int:
        with self._window._session_factory() as session:
            repository = InventoryRepository(session)
            records = (repository.get_by_path(Path(path)) for path in paths)
            return sum(
                1
                for record in records
                if record is not None and record.review_state is ReviewState.REQUIRED
            )

    def show_assistant_search_in_library(self, text: str) -> None:
        """A result link: the Library search the Assistant used."""

        # 0.8.10: the State and Format filters reset too, so the search is the one used.
        self._window.library_page.reset_inventory_filter_controls()
        self._window.library_page.inventory_search_box.blockSignals(True)
        self._window.library_page.inventory_search_box.setText(text)
        self._window.library_page.inventory_search_box.blockSignals(False)
        self._window.library_page.apply_inventory_filters()
        self._window.navigation.setCurrentRow(Workspace.LIBRARY)

    def show_assistant_tracks_in_library(self, paths: tuple[str, ...], _label: str) -> None:
        """A result link: exactly the Assistant's tracks in Library (Clear filters ends it)."""

        chosen = tuple(paths)
        if not chosen:
            return
        # 0.8.10: the search, State and Format filters show none of their own. 0.9.11: nor does
        # an Analytics bar, which would list its own songs again at the next filter; and the
        # songs are listed under Tracks, also when Library last showed the albums.
        self._window.library_page.set_library_analytics_slice(None, apply=False)
        self._window.library_page.reset_inventory_filter_controls()
        self._window.library_workspace.show_library_view("tracks")
        self._window._assistant_library_paths = chosen
        self._window.inventory_model.set_filter(
            InventoryFilter(
                scope_files=tuple(Path(path) for path in chosen),
                scope_required=True,
                include_unavailable=False,
            )
        )
        self._window.library_page.refresh_inventory_filter_count()
        # 0.8.34: once the tracks are shown (read on a worker in the desktop application).
        self._window.inventory_model.when_reloaded(self._select_first_library_track)
        self._window.navigation.setCurrentRow(Workspace.LIBRARY)

    def _select_first_library_track(self) -> None:
        self._window.library_page.inventory_table.clearSelection()
        if self._window.inventory_model.rowCount() > 0:
            self._window.library_page.inventory_table.selectRow(0)
        self._window.library_actions_controller.update_library_actions()

    def review_assistant_tracks(self, paths: tuple[str, ...]) -> None:
        """A result link: Review, with the Assistant's tracks selected where they are listed."""

        self._window.navigation.setCurrentRow(Workspace.REVIEW)
        if (
            self._window.review_page.review_search_box.text()
            or self._window._review_state_filter != "all"
        ):
            self._window.review_queue_controller.clear_review_filters()
        self._window.review_queue_controller.select_review_paths(
            tuple(Path(path) for path in paths)
        )

    def open_assistant_workspace(self, name: str) -> None:
        target = {
            "review": Workspace.REVIEW,
            "history": Workspace.ACTIVITY,
            "activity": Workspace.ACTIVITY,
            "duplicates": Workspace.DUPLICATES,
            "library": Workspace.LIBRARY,
        }.get(name)
        if target is not None:
            self._window.navigation.setCurrentRow(target)
