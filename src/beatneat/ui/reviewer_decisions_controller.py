"""Reviewer decisions and Write a cover (cover-only) from Library and Review.

``ReviewerDecisionsController`` runs the reviewer decisions of the selected track (record, revoke
and list them; the decisions tab of Review's queue; opening a decision's track in Library or
Review) and opens the five-step Write a cover page with the selected tracks and any reviewed
cover. Recording a decision leaves the file alone. The page writes through the verified artwork
path with its backup, journal and Undo.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Slot

from beatneat.automation.standing_decision_contract import standing_candidate_digest
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.providers.artwork_policy import REVIEWER_FILE_PROVIDER
from beatneat.providers.reviewer_artwork import ReviewerArtworkError, file_url_path
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import waits_for
from beatneat.ui.cover_only_dialog import CoverOnlyTrack, CoverPrefill
from beatneat.ui.desktop_writer import review_status_words
from beatneat.ui.navigation_map import NAV_ENTRIES, Workspace
from beatneat.ui.review_selection_facts import SelectedReviewPaths
from beatneat.ui.reviewer_decisions import (
    DecisionSelection,
    DecisionTrack,
    decision_candidate,
)
from beatneat.ui.window_controller import WindowController

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.ui.tool_server_service import ToolService


class ReviewerDecisionsController(WindowController):
    """Runs reviewer decisions and Write a cover for one track."""

    def review_decision_paths(self) -> SelectedReviewPaths:
        """The selected Review tracks in display order (equal to the tuple of their paths).

        0.8.62: read from the selection's ranges, with a ``Path`` made only for each track
        read (a ``Path`` and a record per selected row, three times per Shift-click before)."""

        return SelectedReviewPaths.of(
            self._window._review_items,
            self._window.review_page.review_model.rows,
            self._window.review_selection_controller.selection_spans(),
        )

    def review_decision_blocker(self, paths: Sequence[Path], *, ask: bool) -> str | None:
        """As for Approve Values: not while a background task processes these tracks, nor while
        this window may not write (0.8.x, unreleased, part X5: said in the panel, the window's
        status line and the write-refused banner). 0.9.7 (owner ruling): at a click (``ask``)
        a read-only refusal also asks whether to switch this window to writing."""

        if self._window._background_processing_conflicts(tuple(path.absolute() for path in paths)):
            return "Paused · a selected track is still being processed; decide when it finishes."
        refused: list[str] = []
        if self._window.writer_lease_controller.refuse_review_change(
            "Not recorded", "decide", refused.append, ask=ask
        ):
            return review_status_words(refused[0])
        return None

    def record_decision_blocker(self, paths: Sequence[Path]) -> str | None:
        window = self._window
        if not window.writer_lease_controller.tool_server_connected():
            # Only at the decision dialogs' clicks (record, revoke): it asks.
            return self.review_decision_blocker(paths, ask=True)

        if window._background_processing_conflicts(tuple(paths)):
            return waits_for("the background read of this track")
        return None

    def capture_decision_service(self) -> Callable[[], ToolService]:
        """Keep the record or revoke dialog on the writer it opened with."""

        window = self._window
        lease = window.writer_lease_controller
        holder = lease.tool_server_holder()

        def connect() -> ToolService:
            if holder is None:
                if window.database_writer_state != "ready":
                    raise ValueError("The database writer changed. Reopen the decision.")
                return window._create_ui_automation_service()
            from beatneat.ui.tool_server_service import ToolServerService

            writer = lease.connect_tool_server(expected_holder=holder)
            if writer is None:
                raise ValueError("The database writer changed. Reopen the decision.")
            return ToolServerService(window._create_ui_automation_service(), writer)

        return connect

    def review_decision_selection(self) -> DecisionSelection:
        """The selected Review tracks with their candidate (one row: the chosen one)."""

        page = self._window.review_page
        rows = sorted(index.row() for index in page.review_table.selectionModel().selectedRows())
        rows = [row for row in rows if 0 <= row < len(self._window._review_items)]
        single = len(rows) == 1
        tracks: list[DecisionTrack] = []
        date_choice: str | None = None
        with self._window._session_factory() as session:
            repository = IdentificationReviewRepository(session)
            for row in rows:
                item = self._window.review_queue_controller.review_item_at_row(row)
                path = Path(item.path)
                if single:
                    candidates = list(self._window.review_selection.candidates)
                    wanted = self._window.review_selection.candidate_id or item.top_candidate_id
                else:
                    candidates = repository.list_current_candidates(path, limit=256)
                    wanted = item.top_candidate_id
                candidate = next((value for value in candidates if value.id == wanted), None)
                if (
                    single
                    and candidate is not None
                    and not page.lock_date_field_checkbox.isChecked()
                ):
                    choice = self._window.review_fields_controller.review_date_choice(candidate)
                    if choice != item.current_date:
                        date_choice = choice
                active = (
                    repository.get_approved_decision(path, candidate.id)
                    if not single and candidate is not None
                    else None
                )
                tracks.append(
                    DecisionTrack(
                        path=path,
                        current={
                            "title": item.current_title,
                            "artist": item.current_artist,
                            "album": item.current_album,
                            "album_artist": item.current_album_artist,
                            "date": item.current_date,
                            "genre": item.current_genre,
                            "composer": item.current_composer,
                        },
                        candidate=decision_candidate(candidate),
                        inventory_id=item.inventory_record_id,
                        approval_id=None if active is None else active.id,
                        candidate_sha256=(
                            standing_candidate_digest(candidate)
                            if not single and candidate is not None
                            else None
                        ),
                    )
                )
        locks: tuple[str, ...] = ()
        cover: CoverPrefill | None = None
        if single:
            locks = tuple(
                name
                for name, checkbox in (
                    ("filename", page.lock_filename_field_checkbox),
                    ("title", page.lock_title_field_checkbox),
                    ("artist", page.lock_artist_field_checkbox),
                    ("album", page.lock_album_field_checkbox),
                    ("date", page.lock_date_field_checkbox),
                    ("genre", page.lock_genre_field_checkbox),
                    ("composer", page.lock_composer_field_checkbox),
                    ("producer", page.lock_producer_field_checkbox),
                    ("publisher", page.lock_publisher_field_checkbox),
                )
                if checkbox.isChecked()
            )
            cover = self._review_cover_prefill()
        return DecisionSelection(
            tracks=tuple(tracks), locks=locks, cover=cover, date_choice=date_choice
        )

    def _review_cover_prefill(self) -> CoverPrefill | None:
        """The cover the Review gallery has selected (its SHA-256 once the full image was read)."""

        if self._window.review_page.keep_current_artwork_checkbox.isChecked():
            return CoverPrefill("keep_current", description="Keep current artwork is checked.")
        candidate = self._window.review_selection.artwork_candidate
        if candidate is None:
            return None
        image = candidate.image
        provenance = self._window.review_selection.artwork_provenance
        sha256 = None if provenance is None else provenance.payload_sha256
        if image.provider_key == REVIEWER_FILE_PROVIDER:
            try:
                path = file_url_path(image.image_url)
            except ReviewerArtworkError:
                return None
            return CoverPrefill(
                "file",
                image_path=str(path),
                sha256=sha256,
                description="The image file chosen in the cover gallery is filled in.",
            )
        if image.provider_key in {"local", "plex"} or not image.image_url.startswith("https://"):
            return None
        return CoverPrefill(
            "url",
            image_url=image.image_url,
            sha256=sha256,
            description=(
                f"The cover selected in the gallery ({image.provider_name}) is filled in"
                + ("." if sha256 else "; View full resolution first to bind its SHA-256.")
            ),
        )

    @Slot(str)
    def on_review_decision_recorded(self, message: str) -> None:
        """A decision recorded or revoked from the Review inspector."""

        page = self._window.review_page
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        page.reviewer_decision_panel.refresh()
        if page.reviewer_decisions_view.loaded:
            page.reviewer_decisions_view.load()
        page.review_action_status.setToolTip("")
        page.review_action_status.setText(message)

    @Slot(str)
    def on_decision_list_changed(self, message: str) -> None:
        """A decision revoked or reconciled from the Decisions list."""

        page = self._window.review_page
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        page.reviewer_decision_panel.refresh()
        page.review_action_status.setToolTip("")
        page.review_action_status.setText(message)

    @Slot()
    def show_all_reviewer_decisions(self) -> None:
        page = self._window.review_page
        page.review_queue_tabs.setCurrentWidget(page.reviewer_decisions_view)
        if not page.reviewer_decisions_view.loaded:
            page.reviewer_decisions_view.load()
        page.reviewer_decisions_view.table.setFocus()

    @Slot(int)
    def on_review_queue_tab_changed(self, _index: int) -> None:
        page = self._window.review_page
        if (
            page.review_queue_tabs.currentWidget() is page.reviewer_decisions_view
            and not page.reviewer_decisions_view.loaded
        ):
            page.reviewer_decisions_view.load()

    @Slot(str)
    def open_decision_track(self, path_text: str) -> None:
        """Select a decision's track in Proposals, else show it in Library (a kept track)."""

        page = self._window.review_page
        path = Path(path_text)
        page.show_identification_proposals()
        found = self._window.review_queue_controller.select_review_path(path)
        if not found and self._window.review_queue_controller.has_review_filters():
            self._window.review_queue_controller.clear_review_filters()
            found = self._window.review_queue_controller.select_review_path(path)
        if found:
            page.review_table.setFocus()
            page.review_action_status.setText(f"{path.name} · selected in Proposals")
            return
        self._show_path_in_library(path)

    @Slot(str)
    def show_path_in_library(self, path_text: str) -> None:
        """Review's Kept list (0.8.58): show a kept track in Library."""

        self._show_path_in_library(Path(path_text))

    def _show_path_in_library(self, path: Path) -> None:
        """Open Library with ``path`` found by its file name and selected."""

        self._window.library_page.inventory_search_box.blockSignals(True)
        self._window.library_page.inventory_pipeline_filter.blockSignals(True)
        self._window.library_page.inventory_search_box.setText(path.name)
        index = self._window.library_page.inventory_pipeline_filter.findData("all")
        if index >= 0:
            self._window.library_page.inventory_pipeline_filter.setCurrentIndex(index)
        self._window.library_page.inventory_search_box.blockSignals(False)
        self._window.library_page.inventory_pipeline_filter.blockSignals(False)
        self._window.library_page.apply_inventory_filters()
        wanted = path.absolute()

        def select_wanted() -> None:
            for row in range(self._window.inventory_model.rowCount()):
                if self._window.inventory_model.record_at(row).path.absolute() == wanted:
                    self._window.library_page.inventory_table.selectRow(row)
                    break

        # 0.8.34: once the filtered tracks are shown (read on a worker in the desktop app).
        self._window.inventory_model.when_reloaded(select_wanted)
        self._window.navigation.setCurrentRow(Workspace.LIBRARY)
        self._window.library_page.inventory_table.setFocus()

    def open_library_cover_only(self) -> None:
        """Start the cover audit from the selected Library tracks."""

        actions = self._window.library_actions_controller
        paths = actions.selected_inventory_paths()
        if not paths:
            self._window._show_notice_box(
                "Select tracks",
                "Select the Library tracks whose covers you want to review.",
                warning=True,
            )
            return
        self.open_cover_tool(paths=paths, origin=Workspace.LIBRARY)

    @Slot()
    def open_review_artist_images(self) -> None:
        if (path := self._window.review_selection.review_path) is not None:
            self.open_artist_images(path)

    def open_artist_images(self, path: Path) -> None:
        from beatneat.ui.artist_images_dialog import ArtistImagesDialog

        window = self._window
        dialog = ArtistImagesDialog(
            window._create_ui_automation_service,
            path,
            # Only at its write clicks (preview, save, undo): a read-only refusal asks.
            write_blocker=lambda: window.writer_lease_controller.ask_if_read_only(
                window.track_menu_controller.change_blocker("files")
                or self.review_decision_blocker((path,), ask=True),
                "save the artist image",
            ),
            parent=window,
        )
        dialog.changed.connect(window.activity_controller.mark_stale)
        dialog.exec()
        dialog.deleteLater()

    @Slot()
    def open_review_cover_only(self) -> None:
        """Review > Write a cover…: the selected track, the gallery's cover filled in."""

        path = self._window.review_selection.review_path
        rows = self._window.review_page.review_table.selectionModel().selectedRows()
        if path is None or not rows:
            self._window.review_page.cover_art_metadata_status.setText(
                "Select the Review tracks whose covers you want to review."
            )
            return
        paths = self.review_decision_paths()
        items = [self._window.review_queue_controller.review_item_at_row(row.row()) for row in rows]
        item = next(
            (item for item in items if Path(item.path) == path),
            items[0],
        )
        candidate = next(
            (
                value
                for value in self._window.review_selection.candidates
                if value.id == self._window.review_selection.candidate_id
            ),
            None,
        )
        label = (
            None
            if candidate is None
            else " · ".join(value for value in (candidate.album, candidate.edition) if value)
            or candidate.title
        )
        track = CoverOnlyTrack(
            path=Path(item.path),
            title=item.current_title,
            artist=item.current_artist,
            album=item.current_album,
            album_artist=item.current_album_artist,
            date=item.current_date,
            candidate_id=None if candidate is None else candidate.id,
            candidate_label=label,
        )
        prefill = self._review_cover_prefill()
        self.open_cover_tool(
            paths=paths,
            anchor=track,
            prefill=prefill,
            origin=Workspace.REVIEW,
        )

    def open_cover_tool(
        self,
        *,
        paths: Sequence[Path] = (),
        anchor: CoverOnlyTrack | None = None,
        prefill: CoverPrefill | None = None,
        stand_in: bool = False,
        origin: Workspace = Workspace.TOOLS,
        origin_name: str | None = None,
        record_ids: Sequence[int] = (),
        prepared: tuple[AutomationService, dict[str, Any], bytes] | None = None,
        blocker: Callable[[Sequence[Path]], str | None] | None = None,
        prepared_check: Callable[[], str | None] | None = None,
        written: Callable[[frozenset[int]], None] | None = None,
    ) -> None:
        from beatneat.ui.write_cover_page import WriteCoverTool

        window = self._window
        routed = (
            origin in {Workspace.TOOLS, Workspace.LIBRARY, Workspace.REVIEW} and prepared is None
        )
        tool = WriteCoverTool(
            window._user_settings,
            window._create_ui_automation_service,
            paths=paths,
            anchor=anchor,
            prefill=prefill,
            stand_in=stand_in,
            blocked=blocker or (lambda paths: self.cover_write_blocker(paths, routed=routed)),
            server_file_only=(
                window.writer_lease_controller.tool_server_connected if routed else None
            ),
            record_ids=record_ids,
            prepared=prepared,
            prepared_check=prepared_check,
            written=written,
        )

        def choose_songs() -> None:
            window.navigation.setCurrentRow(Workspace.LIBRARY)
            window.status_label.setText(words.COVER_LIBRARY_HELP())
            window.library_page.inventory_table.setFocus()

        tool.choose_library = choose_songs
        source = None
        if origin != Workspace.TOOLS:
            name = origin_name or next(
                (entry.label for entry in NAV_ENTRIES if entry.workspace == origin),
                "Previous workspace",
            )
            source = (name, lambda: window.navigation.setCurrentRow(origin))
        window.navigation.setCurrentRow(Workspace.TOOLS)
        window.lazy_pages.ensure(Workspace.TOOLS)
        window.tools_workspace.open_tool(
            "cover_only",
            adapter=tool,
            origin=source,
            audit_on_open=bool(paths or anchor or record_ids),
        )

    def local_write_blocker(self, action: str) -> Callable[[Sequence[Path]], str | None]:
        """0.9.7 review: for a dialog that writes through this window's own service (never the
        automation server), such as lyrics. At its write click a read-only window refuses
        before anything is written, says why and asks whether to switch (``action``); then the
        checks of ``cover_only_write_blocker``."""

        window = self._window

        def blocker(paths: Sequence[Path]) -> str | None:
            reason = window.track_menu_controller.change_blocker("files")
            return window.writer_lease_controller.ask_if_read_only(
                reason, action
            ) or self.cover_only_write_blocker(paths)

        return blocker

    def cover_write_blocker(self, paths: Sequence[Path], *, routed: bool) -> str | None:
        """0.9.8 (owner ruling): Write a cover from Library, Albums and Review too: a read-only
        window says why at Write and asks whether to switch to writing (the shared page asks),
        unless the background server writes the covers (``routed``). Then the checks of
        ``cover_only_write_blocker``."""

        window = self._window
        menu = window.track_menu_controller
        reason = menu.server_change_blocker("files") if routed else menu.change_blocker("files")
        if reason:
            return window.writer_lease_controller.read_only_reason_for("write covers") or reason
        return self.cover_only_write_blocker(paths)

    def cover_only_write_blocker(self, paths: Sequence[Path]) -> str | None:
        """Why the desktop may not write these files now (the service checks the rest)."""

        if self._window._safe_mode:
            return "Safe Mode does not permit media-file changes."
        if self._window._has_active_job(ignore_identification=True, ignore_library_processing=True):
            job = self._window._blocking_job_key(
                ignore_identification=True, ignore_library_processing=True
            )
            return waits_for(job or "the active job")
        if self._window._background_processing_conflicts(
            tuple(Path(path).absolute() for path in paths)
        ):
            return "A background task is processing one of these files; wait for it to finish."
        return None

    @Slot(object)
    def on_cover_only_changed(self, _result: object) -> None:
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        self._window.history_controller.reload_artwork_transaction_history()
        # The Albums view reads the written album again.
        if hasattr(self._window, "albums_controller"):
            self._window.albums_controller.mark_stale()
