"""Rename selected files from their tags, and undo the last rename.

``FilenameRenameController`` runs Library's and Review's Rename: it builds the rename plan from
the naming settings off the GUI thread (``FilePreflightWorker``), shows the preview of every new
path for one confirmation, renames through ``FileMutationWorker`` with the verified journal and
Undo, and refreshes the Library, Review and the journal. **Undo** puts the last renamed files back
from the restart-safe receipt. A rename changes paths only, never tags. Its jobs are on the job
base (0.8.22): ``preflight_job`` (key ``filename_preflight``) and ``mutation_job``
(``filename_mutation``). A rename of up to 256 files is one transaction whose receipt Undo
restores together, so it can't stop part-way (its controls' tooltips say so); ``closeEvent``
waits for a running rename.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from PySide6.QtCore import QThread, QTimer, Slot

from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenamePlan,
    FilenameRenamePreview,
    FilenameRenameReceipt,
    FilenameRenameService,
    FilenameRenameSkip,
)
from beatneat.application.folder_rest import COMES_BACK, moved_along_line
from beatneat.application.folder_rest_plan import DOUBT, FolderRestChoice, listed
from beatneat.application.media_server_settings import navidrome_reads_first
from beatneat.application.move_warnings import preview_moves, warning_lines
from beatneat.application.over_long_paths import PLEX_NOTE as OVER_LONG_PLEX_NOTE
from beatneat.application.playlist_file_updates import (
    playlist_notice_line,
    problems_needing_choice,
)
from beatneat.application.playlists_left import PLAYLISTS_LEFT
from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
from beatneat.application.recovery_reservation import ApplyReservation
from beatneat.automation import full_auto_recovery, tool_recovery
from beatneat.automation.desktop_server import (
    LONG_PREVIEW_TIMEOUT_SECONDS,
    SERVER_MODE_LABEL,
    DesktopServer,
    DesktopServerUnavailable,
)
from beatneat.automation.move_after_tags import MOVE_ANYWAY, WhenUnread
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.repositories import RootRepository
from beatneat.ui import plex_undo, thread_lifetime, write_questions
from beatneat.ui import review_messages as words
from beatneat.ui.album_notes import (
    kept_folder_note,
    recovered_cover_note,
    rename_failure,
    staying_files_note,
    year_note,
)
from beatneat.ui.background_workers import FileMutationWorker, FilePreflightWorker
from beatneat.ui.home_workspace import plural
from beatneat.ui.messages_tools_audio import INTEGRITY_CHECK_CHANGED
from beatneat.ui.messages_tools_shared import RENAME_STOPPED, WRITE_STOPPED_CHECK
from beatneat.ui.messages_write_safety import NAMES_QUESTION, ROOM_CHANGED, ROOM_DESTINATION
from beatneat.ui.playlist_file_confirmation import playlist_exception_dialog_fields
from beatneat.ui.playlists_left_words import playlists_left_words
from beatneat.ui.review_items import (
    KEEP_CURRENT_PATH_MODE,
    REVIEW_REFRESH_HOLD_TEXT,
    other_files_text,
)
from beatneat.ui.window_jobs import JobController, JobControls, WindowJob
from beatneat.ui.window_text import safe_status_error
from beatneat.ui.worker_delivery import JobDelivery
from beatneat.ui.write_confirmation import (
    PreviewChoice,
    WriteConfirmationSpec,
    confirm_write,
    spec_from_legacy,
)
from beatneat.ui.write_dialog import WriteDialogSpec

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


MOVE_FOLDER_REST: Final = "Move the other files in the folder along"
_REST: Final = "files"
_DOUBTFUL: Final = "doubtful folders"


def _skip_reason(item: FilenameRenameSkip) -> str:
    return INTEGRITY_CHECK_CHANGED() if item.changed_since_scan is True else item.reason


def _scope(
    count: int, unchanged: int = 0, skipped: int = 0, *, undo: bool = False, show_all: bool = False
) -> str:
    if undo:
        text = "1 file." if count == 1 else f"{count:,} files."
    else:
        text = (
            "1 file gets a new name or folder."
            if count == 1
            else f"{count:,} files get a new name or folder."
        )
    if unchanged:
        text += " 1 already fits." if unchanged == 1 else f" {unchanged:,} already fit."
    if skipped:
        text += (
            " 1 is left out because of a conflict."
            if skipped == 1
            else f" {skipped:,} are left out because of conflicts."
        )
        text += " See below the table."
    if count > 24 and not show_all:
        text += f" Showing the first 24 of {count:,}."
    return text


def _relative_paths(
    plan: FilenameRenamePlan, *, undo: bool = False, show_all: bool = False
) -> tuple[tuple[str, str], ...]:
    """Keep the two values separate, even when a name itself contains an arrow."""
    pairs = []
    for member in plan.members if show_all else plan.members[:24]:
        old = str(member.source.path.relative_to(member.library_root))
        new = str(member.target_path.relative_to(member.library_root))
        pairs.append((new, old) if undo else (old, new))
    return tuple(pairs)


def _folder_choices(
    preview: FilenameRenamePreview, choice: FolderRestChoice, *, again: bool
) -> tuple[PreviewChoice, ...]:
    """The boxes for an album's other files. A folder that doesn't look like the album's own has
    its own box: off, with the reason, until the person ticks it."""

    doubtful = [folder.source.name for folder in preview.moving_along if folder.doubtful]
    doubtful += [files.folder.name for files in preview.staying_files if files.can_go]
    clear = any(not folder.doubtful for folder in preview.moving_along)
    boxes = []
    if clear or not choice or (again and not doubtful):
        boxes.append(PreviewChoice(_REST, MOVE_FOLDER_REST, bool(choice)))
    if doubtful:
        named = listed([f'"{name}"' for name in dict.fromkeys(doubtful)])
        boxes.append(
            PreviewChoice(
                _DOUBTFUL,
                f"Move the other files in {named} along" + (" too" if boxes else ""),
                choice is True,
                DOUBT,
            )
        )
    return tuple(boxes)


def _chosen(boxes: tuple[PreviewChoice, ...], ticked: frozenset[str]) -> FolderRestChoice:
    if _REST in {box.key for box in boxes} - ticked:
        return False
    return True if _DOUBTFUL in ticked else "own"


def rename_job_conflict(window: MainWindow) -> bool:
    """Whether a running job keeps Rename from starting (``_has_active_job``), except the
    selected proposal's automatic cover search (0.8.36, part RA, U-21): it only reads from the
    cover providers, never the file, and its result is dropped once the renamed row is selected
    again. Rename was refused while it ran (at 200,000 queue rows, while the queue was read
    beside it, for minutes; the click was lost and the status line soon said Ready)."""

    return window._has_active_job(ignore_cover_discovery=True)


@dataclass(frozen=True, slots=True)
class FilenameRenamePreflight:
    preview: FilenameRenamePreview
    recovery_capacity: RecoveryCapacityAssessment
    server_plan: _ServerFilenamePlan | None = None
    second: full_auto_recovery.SecondFolder | None = None


@dataclass(frozen=True, slots=True)
class _ServerFilenamePlan:
    writer: DesktopServer
    paths: tuple[Path, ...]
    selection_source: str
    arguments: dict[str, object]
    history: dict[str, object]


def _playlists_left(receipt: FilenameRenameReceipt) -> str:
    """0.9.10: the playlists that this Undo leaves as they are ("": none)."""

    return playlists_left_words(
        [{PLAYLISTS_LEFT: [each.document() for each in receipt.playlists_left]}]
    )


class FilenameRenameController(JobController):
    """Renames the selected files from their tags, and undoes the last rename."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.64: library folders the playlist search could not look in, said in the finished
        # rename's status when they opened no confirmation.
        self._unasked_folder_line = ""
        self._immediate_history = ""
        # 0.9.2: the same preview with the other choice for an album's other files, the choice
        # shown now, and the Rename an Undo puts back.
        self._preview_again: Callable[..., None] | None = None
        self._moves_folder_rest: FolderRestChoice = False
        self._asked_again = False
        self._undoing: str | None = None
        # 0.8.22: the preview and the rename on the job base.
        self.preflight_job: WindowJob[FilePreflightWorker] = WindowJob(
            "filename_preflight",
            closing_status="Waiting for filename safety checks before exit...",
            disables_cancel_button=False,
            label="Checking new file names",
            controls=JobControls(
                pause_note=(
                    "The rename preview reads the selected files' tags in seconds and changes "
                    "nothing; it can't hold part-way."
                ),
                stop_note=(
                    "The rename preview changes nothing; close the question that follows to "
                    "rename nothing."
                ),
            ),
        )
        self.mutation_job: WindowJob[FileMutationWorker] = WindowJob(
            "filename_mutation",
            closing_status="Waiting for the rename to finish before exit...",
            disables_cancel_button=False,
            label="Renaming files",
            controls=JobControls(
                pause_note=(
                    "A rename of the selected files is one transaction (at most 256 files): it "
                    "can't hold part-way."
                ),
                stop_note=(
                    "A rename is one transaction whose receipt Undo restores together: it can't "
                    "pause or be cancelled part-way. Undo puts every name back."
                ),
                writes_files=True,
            ),
        )
        self._pending_filename_plan: FilenameRenamePlan | None = None
        self._last_filename_receipt: FilenameRenameReceipt | None = None
        self._filename_mutation_action: Literal["apply", "undo"] | None = None
        self._filename_terminal_status: tuple[str, str] | None = None
        self._filename_mutation_remote = False
        # 0.8.64: the rename's room in the recovery folder, from its preview to its write, with
        # one owner (application/recovery_reservation): given back exactly once when no write
        # takes it (declined, nothing to rename, refused, failed, closed).
        self._preview_reservation: ApplyReservation | None = None
        self._write_reservation: ApplyReservation | None = None

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.preflight_job, self.mutation_job)

    def shutdown(self) -> None:
        self._drop_preview_reservation()  # 0.8.64: the window closes: no write takes it
        super().shutdown()

    def _drop_preview_reservation(self) -> None:
        """0.8.64: the preview ended without a write: its room goes back (a check still
        running gives its own back as soon as it makes it)."""

        reservation, self._preview_reservation = self._preview_reservation, None
        if reservation is not None and not reservation.handed_to_write:
            reservation.give_back()

    def _end_write_reservation(self, *, committed: bool) -> None:
        """0.8.64: a rename keeps every backup for Undo, so a committed one keeps its room; a
        failed one keeps it once it began its backups, else gives it back."""

        reservation, self._write_reservation = self._write_reservation, None
        if reservation is None:
            return
        if committed or reservation.writing:
            reservation.keep()
        else:
            reservation.give_back()

    def _set_filename_rename_status(self, message: str, *, detail: str = "") -> None:
        """Publish filename-operation feedback both globally and beside the Apply controls."""

        for label in (self._window.status_label, self._window.review_page.review_action_status):
            label.setText(message)
            label.setToolTip(detail)
            label.setAccessibleDescription(detail or message)

    @Slot()
    def rename_selected_files(self) -> None:
        """Prepare an exact, byte-preserving naming-format transaction."""

        selected, selection_source = (
            self._window.library_actions_controller.filename_rename_selection()
        )
        self._rename(selected, selection_source)

    @Slot()
    def rename_library_selection(self, paths: tuple[Path, ...] | None = None) -> None:
        """Rename exactly the Library's selected files (0.8.21: Library's right-click menu).

        The same preview, confirmation and transaction as Rename; only the scope is fixed to
        the Library's selection, even while Review has rows selected.
        """

        selected = self._window.library_actions_controller.selected_inventory_paths()
        if paths is not None and paths != selected:
            self._set_filename_rename_status("The Library selection changed. Open the menu again.")
            return
        self._rename(selected, "Library")

    def rename_review_selection(self, paths: tuple[Path, ...]) -> None:
        """Keep the Review menu's selected paths through its preview."""

        if self._window.library_actions_controller.selected_review_paths() != paths:
            self._set_filename_rename_status("The Review selection changed. Open the menu again.")
            return
        self._rename(paths, "Apply")

    def shorten_paths(self, paths: tuple[Path, ...]) -> None:
        """Library health's Shorten names (0.8.x, unreleased): the rename preview of exactly the
        files whose path is too long to write, to their standard name shortened to fit; the
        other files stay as they are. Allowed under Keep current path too."""

        self._rename(paths, "Library health", over_long_only=True)

    def _remote_writer(self) -> DesktopServer:
        writer = self._window.writer_lease_controller.connect_tool_server()
        if writer is None:
            raise DesktopServerUnavailable("The database writer changed. Preview the rename again.")
        return writer

    def _server_rename_receipt(
        self, writer: DesktopServer, operation: str, arguments: dict[str, object]
    ) -> FilenameRenameReceipt:
        result = writer.run_operation(operation, arguments, progress=lambda *_args: None)
        operation_id = result.get("operation_id")
        if not isinstance(operation_id, str):
            raise FilenameRenameError("The server returned no verified receipt. Check Activity.")
        parent: str | None = None
        if operation == "library.rename.undo":
            requested = arguments.get("operation_id")
            if not isinstance(requested, str) or result.get("parent_operation_id") != requested:
                raise FilenameRenameError("The server returned a different Undo. Check Activity.")
            parent = requested
        receipt = FilenameRenameService(self._window._session_factory).committed_receipt(
            operation_id, undo_of=parent
        )
        return replace(
            receipt,
            lyrics_notes=tuple(result.get("lyrics_notes", ())),
            plain_image_notes=tuple(result.get("folder_image_notes", ())),
            refused=tuple(result.get("refused", ())),
        )

    def _rename(
        self,
        selected: tuple[Path, ...],
        selection_source: str,
        *,
        over_long_only: bool = False,
        move_folder_rest: FolderRestChoice = None,
    ) -> None:
        if self._window._safe_mode:
            self._set_filename_rename_status("Filename updates are disabled in Safe Mode")
            return
        if (
            selection_source == "Apply"
            and self._window.review_queue_controller._review_rows_predate_write
        ):
            self._set_filename_rename_status(REVIEW_REFRESH_HOLD_TEXT)
            return
        if blocker := self._window._blocking_job_key(ignore_cover_discovery=True):
            self._set_filename_rename_status(self._window._retry_after_job(blocker))
            return
        if len(selected) > 256 and not over_long_only:
            self._window.library_page.show_whole_rename(selected=selected)
            return
        if not 1 <= len(selected) <= 256:
            self._set_filename_rename_status(
                "Select between 1 and 256 Apply proposal rows or Library files to rename"
            )
            return
        if (
            self._window._user_settings.path_update_mode == KEEP_CURRENT_PATH_MODE
            and not over_long_only
        ):
            self._set_filename_rename_status("Choose a naming format in Settings first")
            return
        backup_value = self._window._user_settings.backup_directory
        if not backup_value:
            self._set_filename_rename_status(
                "Choose a backup directory in Settings > Backups and recovery first"
            )
            return

        def again() -> None:
            self._rename(
                selected,
                selection_source,
                over_long_only=over_long_only,
                move_folder_rest=move_folder_rest,
            )

        if reason := self._window.track_menu_controller.server_change_blocker("files"):
            self._set_filename_rename_status(reason)
            self._window.writer_lease_controller.ask_to_write(
                "rename files",
                retry=again,
            )
            return
        if self._window.writer_lease_controller.server_click("rename files", again):
            return
        remote = self._window.database_writer_state != "ready"
        naming_template = self._window._user_settings.naming_template
        include_disc = self._window._user_settings.include_disc_when_single
        # The person asked for this preview, so it is shown whatever it holds.
        self._asked_again = move_folder_rest is not None
        doubtful_folders = move_folder_rest is True
        if move_folder_rest is None:
            move_folder_rest = "own" if self._window._user_settings.move_folder_rest else False
        # 0.9.2: the confirmation can ask for this preview again with the other choice.
        self._preview_again = partial(
            self._rename, selected, selection_source, over_long_only=over_long_only
        )
        self._moves_folder_rest = move_folder_rest
        backup_root = Path(backup_value).expanduser().absolute()
        if remote:
            backup_root = backup_root.resolve(strict=False)
        self._drop_preview_reservation()
        reservation = self._preview_reservation = ApplyReservation()
        controls = self._window.backup_controls
        saved = self._window._user_settings
        factory = self._window._session_factory

        def build(root: Path) -> FilenameRenamePreview:
            return FilenameRenameService(factory).preview(
                selected,
                naming_template=naming_template,
                include_disc_when_single=include_disc,
                backup_root=root,
                over_long_only=over_long_only,
                include_playlist_files=True,
                whole_albums=True,
                move_folder_rest=bool(move_folder_rest),
                doubtful_folders=doubtful_folders,
            )

        def assess(preview: FilenameRenamePreview) -> RecoveryCapacityAssessment:
            root = preview.plan.backup_root
            return controls.assess_recovery_capacity(
                root,
                planned_file_count=preview.plan.file_count,
                planned_bytes=preview.plan.backup_bytes,
                on_reserved=reservation.holder(controls.configured_spelling(root)),
            )

        def prepare() -> FilenameRenamePreflight:
            writer = self._remote_writer() if remote else None
            preview = build(backup_root)
            check = assess(preview)
            second = None
            expected = preview.plan.plan_id
            if not check.allowed and saved.full_auto_recovery_response == "secondary":
                with factory() as session:
                    roots = [root.path for root in RootRepository(session).list_roots()]
                try:
                    second = full_auto_recovery.checked_folder(saved, roots)
                except (OSError, RuntimeError, ValueError):
                    return FilenameRenamePreflight(preview, check)
                preview = build(second.root)
                check = assess(preview)
                second.require_same(preview.plan.backup_root)
                expected = tool_recovery.bound(preview.plan.plan_id, second)
            if not check.allowed:
                return FilenameRenamePreflight(preview, check)
            server_plan = None
            if writer is not None:
                arguments: dict[str, object] = {
                    "paths": [str(path) for path in selected],
                    "over_long_only": over_long_only,
                    "move_folder_rest": move_folder_rest,
                }
                official = writer.call(
                    "library.rename.preview", arguments, timeout=LONG_PREVIEW_TIMEOUT_SECONDS
                )
                from beatneat.application.playlist_file_updates import (
                    playlist_exception_preview_fields,
                )

                exceptions = playlist_exception_preview_fields(
                    preview.plan.plan_id, preview.playlist_problems, preview.playlist_notes
                )
                exception_id = exceptions["playlist_exception_confirmation_id"]
                if (
                    official.get("confirmation_id") != expected
                    or official.get("playlist_exception_confirmation_id") != exception_id
                ):
                    raise FilenameRenameError(
                        "The server's exact rename preview changed. Preview the selection again."
                    )
                capacity = official.get("recovery_capacity")
                if not isinstance(capacity, dict) or capacity.get("allowed") is not True:
                    raise FilenameRenameError(
                        "The server could not verify enough recovery space for this rename."
                    )
                server_plan = _ServerFilenamePlan(
                    writer,
                    selected,
                    selection_source,
                    {
                        **arguments,
                        "confirmation_id": expected,
                        **(
                            {"playlist_exception_confirmation_id": exception_id}
                            if exception_id is not None
                            else {}
                        ),
                    },
                    {"media_server_warning": official.get("media_server_warning")},
                )
            return FilenameRenamePreflight(
                preview=preview,
                recovery_capacity=check,
                server_plan=server_plan,
                second=second,
            )

        self.preflight_job.begin(None)
        self.preflight_job.abandon_before_confirmation = (lambda: True) if remote else None
        self.preflight_job.thread = QThread(self._window)
        self.preflight_job.worker = FilePreflightWorker(prepare)
        self.preflight_job.worker.moveToThread(self.preflight_job.thread)
        delivery = JobDelivery(self.preflight_job)
        delivery.succeeded.connect(self._on_filename_preview_ready)
        delivery.failed.connect(self._on_filename_preview_failed)
        self._set_filename_rename_status(
            "Preparing exact filename preview for "
            f"{plural(len(selected), f'selected {selection_source} track')}…",
            detail="Reading exact source identities in the background; no file has changed.",
        )
        self._window.library_actions_controller.update_library_actions()
        thread_lifetime.start_worker(self.preflight_job.thread, self.preflight_job.worker)

    def _finish_filename_preflight(self) -> None:
        self.preflight_job.release()
        self._window.library_actions_controller.update_library_actions()

    @Slot(object)
    def _on_filename_preview_ready(self, result: object) -> None:
        if self.preflight_job.preview_abandoned:
            return
        try:
            self._present_filename_preview(result)
        finally:
            # 0.8.64: declined, nothing to rename, refused, a warning answered No, a selection
            # that changed: no write took the room, so it goes back.
            self._drop_preview_reservation()

    def _present_filename_preview(self, result: object) -> None:
        self._finish_filename_preflight()
        if not isinstance(result, FilenameRenamePreflight):
            self._on_filename_preview_failed("Filename preview returned no usable plan.")
            return
        if not result.recovery_capacity.allowed:
            message = result.recovery_capacity.message
            self._set_filename_rename_status(
                "Rename blocked by recovery capacity limit", detail=message
            )
            self._window._show_operation_warning("Recovery location limit reached", message)
            return
        if not self._window.backup_controls.confirm_low_disk_warning(result.recovery_capacity):
            self._set_filename_rename_status("Rename cancelled after disk-space warning")
            return
        server_plan = result.server_plan
        second = result.second
        result = result.preview
        plan = result.plan
        skipped_count = len(result.skipped)
        if not plan.members:
            summary = f"No filename updates needed · {result.unchanged_count:,} already matched"
            if skipped_count:
                summary += f" · {plural(skipped_count, 'conflict')} skipped safely"
                detail = "\n".join(
                    f"{item.source_path.name}: {_skip_reason(item)}" for item in result.skipped[:24]
                )
            elif result.album_years or result.kept_album_folders:
                notes = [year_note(album) for album in result.album_years]
                notes += [kept_folder_note(album) for album in result.kept_album_folders]
                detail = "\n".join(notes[:24])
            else:
                detail = "Every selected track already uses the saved naming format."
            self._set_filename_rename_status(summary, detail=detail)
            if self._window.isVisible():
                self._window._show_operation_warning(
                    "Filename unchanged",
                    f"No file was changed.\n\n{detail}",
                )
            return
        # 0.8.x (unreleased): a file renamed because its path was too long says so.
        fitted = set(result.renamed_to_fit)
        policy = self._window._user_settings.tranche_filename_collisions
        show_all = policy in ("ask", "number", "skip", "compare")
        visible_changes = tuple(
            ("Renamed to fit: " if member.source.path in fitted else "")
            + f"{member.source.path.name} → {member.target_path.relative_to(member.library_root)}"
            for member in (plan.members if show_all else plan.members[:24])
        )
        if result.numbered_names and policy == "ask":
            visible_changes += (NAMES_QUESTION(),)
        visible_changes += tuple(
            f"Left out · {item.source_path.name} — {_skip_reason(item)}" for item in result.skipped
        )
        visible_changes += tuple(folder.message for folder in result.moving_along)
        visible_changes += tuple(staying_files_note(folder) for folder in result.staying_files)
        visible_changes += tuple(kept_folder_note(album) for album in result.kept_album_folders)
        # 0.9.2: an album whose songs carry different years says which one it gets, and an album
        # that keeps its folder says why.
        visible_changes += tuple(
            f"Renamed to fit: {member.source.path.relative_to(member.library_root)}"
            for member in plan.members[:24]
            if member.source.path in fitted
        )
        visible_changes += tuple(year_note(album) for album in result.album_years)
        visible_changes += result.cue_sheet_notes
        visible_changes += result.folder_image_notes
        visible_changes += result.plan.lyrics_notes
        visible_changes += tuple(
            f"{'Copy album image' if item.copy else 'Companion file'} · "
            f"{item.source.path} → {item.target_path}"
            for item in plan.companion_moves
        )
        visible_changes += tuple(
            f"Playlist {edit.path}, line {entry.line} · {entry.before} → {entry.after}"
            for edit in plan.playlist_edits
            for entry in edit.entries
        )
        legacy_confirmation = WriteDialogSpec(
            title=(
                (
                    "Shorten 1 name to fit"
                    if len(plan.members) == 1
                    else f"Shorten {len(plan.members):,} names to fit"
                )
                if fitted and len(fitted) == len(plan.members)
                else "Confirm filename updates"
            ),
            operation="Only names and folders change. Tags, sound and covers stay as they are.",
            scope=_scope(
                len(plan.members), result.unchanged_count, skipped_count, show_all=show_all
            )
            + (" " + ROOM_DESTINATION(folder=str(second.root)) if second else ""),
            changes=visible_changes,
            filename_paths=_relative_paths(plan, show_all=show_all),
            unchanged=(
                "Audio and tag bytes",
                "Fingerprints, integrity results, identification evidence, and artwork",
            ),
            sequence=(
                "Revalidate every exact source captured by the preview.",
                "Create and verify byte-identical backups outside the Library.",
                "Publish each unoccupied target without replacing another file.",
                "Remove only the exact original source after target verification.",
                "Update Inventory and record the transaction in Activity with Undo evidence.",
            ),
            reversibility=(
                "Activity's Undo can restore every original path from verified evidence."
                + (f" {OVER_LONG_PLEX_NOTE}" if fitted else "")
            ),
            confirm_label="Rename",
        )
        confirmation: WriteDialogSpec | WriteConfirmationSpec = legacy_confirmation
        history = (
            server_plan.history
            if server_plan is not None
            else preview_moves(
                self._window._user_settings,
                ((member.source.path, member.target_path) for member in plan.members),
            )
        )
        if result.playlist_problems or result.playlist_notes or warning_lines(history):
            confirmation = replace(
                spec_from_legacy(legacy_confirmation),
                **playlist_exception_dialog_fields(
                    (problem.display_document() for problem in result.playlist_problems),
                    warning_lines(history),
                    (note.document() for note in result.playlist_notes),
                ),
            )
        # 0.8.64: library folders the playlist search could not look in, and the playlist
        # review's plain notes (Kodi's), never open the confirmation on their own; their notice
        # is said in the rename's status instead.
        asks = bool(
            server_plan is not None
            or second is not None
            or result.numbered_names
            or (
                history
                and self._window.review_apply_controller.history_notices.needs_confirmation(history)
            )
            or plan.companion_moves
            or any(folder.shown for folder in result.moving_along)
            or self._asked_again
            or plan.playlist_edits
            or problems_needing_choice(result.playlist_problems)
            or not write_questions.immediate_apply(self._window._user_settings)
        )
        self._immediate_history = "" if asks else " ".join(warning_lines(history))
        self._unasked_folder_line = (
            ""
            if asks
            else " ".join(
                (
                    *warning_lines(history),
                    playlist_notice_line(result.playlist_problems, result.playlist_notes),
                    *(year_note(album) for album in result.album_years[:3]),
                    *(kept_folder_note(album) for album in result.kept_album_folders[:3]),
                    *(staying_files_note(folder) for folder in result.staying_files[:3]),
                    *result.cue_sheet_notes[:3],
                    *result.folder_image_notes[:3],
                    *result.plan.lyrics_notes,
                )
            ).strip()
        )
        connection = self._window._user_settings.media_server_navidrome
        if any(navidrome_reads_first(connection, member.source.path) for member in plan.members):
            confirmation = replace(
                confirmation
                if isinstance(confirmation, WriteConfirmationSpec)
                else spec_from_legacy(confirmation),
                optional_choice=MOVE_ANYWAY,
            )
        if choices := _folder_choices(result, self._moves_folder_rest, again=self._asked_again):
            if not isinstance(confirmation, WriteConfirmationSpec):
                confirmation = spec_from_legacy(confirmation)
            confirmation = replace(
                confirmation,
                problems=(
                    *confirmation.problems,
                    *(
                        f"\"{folder.source.name}\" doesn't look like one album's own folder. Check "
                        "the list of its files."
                        for folder in result.moving_along
                        if folder.doubtful
                    ),
                ),
                preview_choices=choices,
                other_files=other_files_text(
                    (folder.document() for folder in result.moving_along),
                    (folder.document() for folder in result.staying_files),
                ),
            )
        move_anyway: list[bool] = []
        again: list[frozenset[str]] = []
        confirmed = not asks or confirm_write(
            self._window,
            confirmation,
            on_choice=move_anyway.append,
            on_preview_again=again.append,
        )
        if again and self._preview_again is not None:
            # Once this preview's room is given back.
            choice = _chosen(choices, again[0])
            QTimer.singleShot(0, partial(self._preview_again, move_folder_rest=choice))
            return
        if not confirmed:
            self._set_filename_rename_status("Filename update cancelled · files unchanged")
            return
        if asks and history and server_plan is None:
            self._window.review_apply_controller.history_notices.confirmed(history)
        unread: WhenUnread = "move" if any(move_anyway) else "leave"
        if server_plan is not None:
            actions = self._window.library_actions_controller
            selected = (
                actions.selected_review_paths()
                if server_plan.selection_source == "Apply"
                else actions.selected_inventory_paths()
                if server_plan.selection_source == "Library"
                else server_plan.paths
            )
            if self._window._safe_mode or selected != server_plan.paths:
                self._set_filename_rename_status("The selection changed. Preview the rename again.")
                return
        elif reason := self._window.track_menu_controller.change_blocker("files"):
            self._set_filename_rename_status(reason)
            return
        self._pending_filename_plan = plan
        self._filename_mutation_action = "apply"
        self._filename_terminal_status = None
        self._filename_mutation_remote = server_plan is not None
        # 0.8.37 (part LA): Plex's new-item watermark, read beside the rename.
        if server_plan is None:
            self._window.plex_sync_controller.note_write_starting()
        self.mutation_job.begin(None)
        self.mutation_job.thread = QThread(self._window)
        # 0.8.64: the rename takes the preview's room (_end_write_reservation).
        reservation, self._preview_reservation = self._preview_reservation, None
        if reservation is not None:
            reservation.handed_to_write = True
        self._write_reservation = reservation

        def backing_up() -> None:
            if reservation is not None:
                reservation.writing = True

        def rename() -> FilenameRenameReceipt:
            if second is not None:
                with self._window._session_factory() as session:
                    roots = [root.path for root in RootRepository(session).list_roots()]
                if full_auto_recovery.checked_folder(self._window._user_settings, roots) != second:
                    raise FilenameRenameError(ROOM_CHANGED())
                second.require_same(plan.backup_root)
                fresh = self._window.backup_controls.assess_recovery_capacity(
                    second.root, planned_file_count=plan.file_count, planned_bytes=plan.backup_bytes
                )
                if not fresh.allowed:
                    raise FilenameRenameError(fresh.message)
            if server_plan is not None:
                backing_up()  # what the server's rename left is its own to say
                return self._server_rename_receipt(
                    server_plan.writer,
                    "library.rename.execute",
                    {**server_plan.arguments, "navidrome_unread": unread}
                    if unread == "move"
                    else server_plan.arguments,
                )
            renames = FilenameRenameService(self._window._session_factory)
            remaining, refused = renames.unchanged_songs(plan, confirmation_id=plan.plan_id)
            if unread == "leave":
                service = self._window._create_ui_automation_service()
                try:
                    service.require_tags_read_by_navidrome(
                        [member.source.path for member in remaining.members]
                    )
                finally:
                    service.close()
            with self._window._playlist_carry_scope(
                [member.source.path for member in remaining.members],
                operation_kind="library.rename",
            ) as playlist_carry:
                receipt = renames.execute(
                    remaining, confirmation_id=remaining.plan_id, backing_up=backing_up
                )
                for member in receipt.plan.members:
                    playlist_carry.moved(member.source.path, member.target_path)
            return replace(receipt, refused=refused)

        self.mutation_job.worker = FileMutationWorker(rename)
        self.mutation_job.worker.external_edits.connect(self._show_external_edits)
        self.mutation_job.worker.moveToThread(self.mutation_job.thread)
        delivery = JobDelivery(self.mutation_job)
        delivery.succeeded.connect(self._on_filename_mutation_finished)
        delivery.failed.connect(self._on_filename_mutation_failed)
        delivery.released.connect(self._on_filename_mutation_thread_finished)
        self._set_filename_rename_status(
            f"Renaming {plural(len(plan.members), 'verified file')}…"
            + (f" · {SERVER_MODE_LABEL}" if server_plan is not None else ""),
            detail="Backups and exact destinations are being verified before each source moves.",
        )
        self._window.library_actions_controller.update_library_actions()
        thread_lifetime.start_worker(self.mutation_job.thread, self.mutation_job.worker)

    @Slot(object)
    def _show_external_edits(self, edits: list[Any]) -> None:
        from beatneat.ui.external_edits import show_external_edits

        if self.sender() is self.mutation_job.worker:
            show_external_edits(self._window, edits)

    @Slot(str)
    def _on_filename_preview_failed(self, message: str) -> None:
        if self.preflight_job.preview_abandoned:
            return
        self._drop_preview_reservation()  # 0.8.64: no write takes it
        if self.preflight_job.thread is not None:
            self._finish_filename_preflight()
        detail = rename_failure(safe_status_error(message))
        self._set_filename_rename_status(
            "Filename preview unavailable · files unchanged", detail=detail
        )
        if self._window.isVisible():
            self._window._show_operation_warning(
                "Filename preview unavailable", f"No file was changed.\n\n{detail}"
            )

    @Slot(object)
    def _on_filename_mutation_finished(self, result: object) -> None:
        if not isinstance(result, FilenameRenameReceipt):
            self._on_filename_mutation_failed("Filename transaction returned no usable receipt.")
            return
        self._end_write_reservation(committed=True)
        self._last_filename_receipt = result
        self._pending_filename_plan = None
        action = self._filename_mutation_action
        plex_note, compare = "", None
        if action == "undo" and not self._filename_mutation_remote:
            plex_note, compare = plex_undo.after_restore(
                self._window,
                ((member.source.path, member.target_path) for member in result.plan.members),
            )
        elif action == "apply" and not self._filename_mutation_remote:
            # 0.9.2: after Undo too; the songs are back in the folder they came from.
            moves = [(member.source.path, member.target_path) for member in result.plan.members]
            targets = tuple(target for _source, target in moves)
            self._window.plex_sync_controller.queue_automatic_plex_sync(
                targets,
                scan_required=True,
                pending_discovery=targets,
                # 0.8.37 (part LA): a file moved to another folder: Plex scans the one it left.
                former_paths=tuple(
                    source for source, target in moves if source.parent != target.parent
                ),
            )
        if action is not None and not self._filename_mutation_remote:
            self._window.queue_media_server_refresh((result.operation_id,))
        status = (
            "Filename Undo completed · "
            f"{plural(len(result.plan.members), 'original path')} restored"
            if action == "undo"
            else f"Filename update completed · {plural(len(result.plan.members), 'file')} verified"
        )
        detail = f"Operation {result.operation_id}; Undo is available from Activity."
        if result.refused:
            from beatneat.ui.messages_write_safety import EDIT_SUMMARY

            names = ", ".join(Path(row["path"]).name for row in result.refused[:3])
            detail = f"{names}  {EDIT_SUMMARY()} {detail}"
        if result.lyrics_notes:
            detail = " ".join((*result.lyrics_notes, detail))
        if result.folder_image_notes:
            detail = " ".join((*result.folder_image_notes[:3], detail))
        playlists = _playlists_left(result)
        if playlists:
            detail = f"{playlists} {detail}"
        undone, self._undoing = self._undoing, None
        along = moved_along_line(self._window._session_factory, undone or result.operation_id)
        if along:
            detail = f"{along} {detail}"
        if action == "apply" and self._unasked_folder_line:
            # 0.8.64: the folders the playlist search could not look in, said here.
            detail = f"{self._unasked_folder_line} {detail}"
            self._unasked_folder_line = ""
        detail += plex_note
        self._filename_terminal_status = (status, detail)
        self._set_filename_rename_status(
            status,
            detail=detail,
        )
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        self._window.library_page.refresh_summary()
        self._window.history_controller.reload_all_history()
        self._window.job_surface_controller.refresh_job_drawer()
        self._set_filename_rename_status(
            status,
            detail=detail,
        )
        renamed = len(result.plan.members)
        self._window.shell.announce(
            f"Restored {plural(renamed, 'file name')}."
            if action == "undo"
            else f"Renamed {plural(renamed, 'file')}.",
            " ".join(filter(None, ("Every original path is back.", along, playlists, plex_note)))
            if action == "undo"
            else detail
            if result.refused
            else f"Every file verified. {along} {self._immediate_history}".strip(),
            view=compare or self._window.shell.view_history("filename"),
            view_label=plex_undo.compare_label() if compare else "View",
            undo=partial(self._undo_filename_change, result.operation_id)
            if action == "apply"
            else None,
            job=self.mutation_job.thread,
        )

    @Slot(str)
    def _on_filename_mutation_failed(self, message: str) -> None:
        self._end_write_reservation(committed=False)
        self._pending_filename_plan = None
        detail = rename_failure(safe_status_error(message))
        self.mutation_job.notify_failure(self._window)
        title = RENAME_STOPPED()
        self._filename_terminal_status = (title, detail)
        self._set_filename_rename_status(title, detail=detail)
        # A refusal says itself that nothing changed. Any other end is only known in Activity.
        settled = message.startswith(("Undo refused.", "Nothing was undone."))
        self._window._show_operation_warning(
            title, detail if settled else f"{detail}\n\n{WRITE_STOPPED_CHECK()}"
        )

    @Slot()
    def _on_filename_mutation_thread_finished(self) -> None:
        close_after = self._window._close_after_scan
        self.mutation_job.release()
        self._filename_mutation_action = None
        self._filename_mutation_remote = False
        self._window._close_after_scan = False
        self._window.library_actions_controller.update_library_actions()
        if hasattr(self._window.history_controller, "filename_transaction_model"):
            self._window.history_controller.reload_filename_transaction_history()
        terminal_status = self._filename_terminal_status
        self._filename_terminal_status = None
        if terminal_status is not None:
            self._set_filename_rename_status(terminal_status[0], detail=terminal_status[1])
        QTimer.singleShot(0, self._window.plex_sync_controller.start_pending_automatic_plex_sync)
        if close_after:
            self._window.close()

    @Slot()
    def undo_last_filename_change(self) -> None:
        self._undo_filename_change(None)

    def _undo_filename_change(self, operation_id: str | None) -> None:
        """An announcement carries its own receipt. The menu asks for the newest."""
        if self._window._safe_mode:
            self._window.status_label.setText(words.SAFE_MODE())
            return
        if job := self._window._blocking_job_key(ignore_cover_discovery=True):
            self._window.status_label.setText(self._window._retry_after_job(job))
            return
        if reason := self._window.track_menu_controller.server_change_blocker("files"):
            self._set_filename_rename_status(reason)
            self._window.writer_lease_controller.ask_to_write(
                "undo the rename", retry=lambda: self._undo_filename_change(operation_id)
            )
            return
        if self._window.writer_lease_controller.server_click(
            "undo the rename", lambda: self._undo_filename_change(operation_id)
        ):
            return
        remote = self._window.database_writer_state != "ready"
        holder = self._window.writer_lease_controller.tool_server_holder() if remote else None
        if remote and holder is None:
            self._set_filename_rename_status("The database writer changed. Open Undo again.")
            return
        if operation_id is None:
            latest = FilenameRenameEventStore(self._window._session_factory).latest_undoable_apply()
            if latest is None:
                self._window.status_label.setText(
                    "No committed filename transaction is available to Undo"
                )
                self._window.history_controller.reload_filename_transaction_history()
                return
            operation_id = latest.operation_id
        try:
            receipt = FilenameRenameService(self._window._session_factory).preview_undo(
                operation_id
            )
        except FilenameRenameError as exc:
            self._on_filename_mutation_failed(str(exc))
            return
        changes = tuple(
            f"{member.target_path} → {member.source.path}" for member in receipt.plan.members[:24]
        )
        # Show the cover warning before a long list of companion paths hides it.
        changes += tuple(recovered_cover_note(note) for note in receipt.recovered_covers)
        if receipt.plan.folder_rest is not None:
            changes += (COMES_BACK,)
        changes += tuple(
            f"Recover copied album image · {item.target_path}"
            if item.copy
            else f"Companion file · {item.target_path} → {item.source.path}"
            for item in receipt.restored_companions
        )
        changes += receipt.lyrics_notes
        changes += receipt.plain_image_notes
        stay = {each.path for each in receipt.playlists_left}
        changes += tuple(
            f"Restore the playlist at {edit.path}"
            for edit in receipt.plan.playlist_edits
            if edit.path not in stay
        )
        if stay:
            changes += (_playlists_left(receipt),)
        if not confirm_write(
            self._window,
            WriteDialogSpec(
                title="Undo filename updates",
                operation="The files get their earlier names and folders back.",
                scope=_scope(len(receipt.plan.members), undo=True),
                changes=(*changes, *plex_undo.question(self._window)),
                filename_paths=_relative_paths(receipt.plan, undo=True),
                unchanged=("Audio and tag bytes", "Current naming settings"),
                sequence=(
                    "Verify every renamed target and transaction backup.",
                    "Refuse Undo if an original path is occupied or a target changed.",
                    "Restore every original path in reverse transaction order.",
                    "Update Inventory and record the immutable Undo in Activity.",
                ),
                reversibility="The rename transaction remains permanently visible in Activity.",
                confirm_label="Undo Filename Changes",
            ),
        ):
            self._window.status_label.setText("Filename Undo cancelled · files unchanged")
            return
        menu = self._window.track_menu_controller
        blocker = menu.server_change_blocker if remote else menu.change_blocker
        if reason := blocker("files"):
            self._set_filename_rename_status(reason)
            return
        operation_id = receipt.operation_id
        self._undoing = operation_id
        self._filename_mutation_action = "undo"
        self._filename_terminal_status = None
        self._filename_mutation_remote = remote
        if not remote:
            self._window.plex_sync_controller.note_write_starting()
        self.mutation_job.begin(None)
        self.mutation_job.thread = QThread(self._window)
        renamed = tuple(member.target_path for member in receipt.plan.members)

        def undo_rename() -> FilenameRenameReceipt:
            if remote:
                lease = self._window.writer_lease_controller
                if lease.tool_server_holder() != holder:
                    raise DesktopServerUnavailable("The database writer changed. Open Undo again.")
                writer = self._remote_writer()
                if lease.tool_server_holder() != holder:
                    raise DesktopServerUnavailable("The database writer changed. Open Undo again.")
                return self._server_rename_receipt(
                    writer, "library.rename.undo", {"operation_id": operation_id}
                )
            service = self._window._create_ui_automation_service()
            try:
                service.let_navidrome_read_tags(renamed)
            finally:
                service.close()
            with self._window._playlist_carry_scope(
                renamed, operation_kind="library.rename.undo"
            ) as playlist_carry:
                restored = FilenameRenameService(self._window._session_factory).undo(operation_id)
                for member in restored.plan.members:
                    playlist_carry.moved(member.target_path, member.source.path)
            return restored

        self.mutation_job.worker = FileMutationWorker(undo_rename)
        self.mutation_job.worker.external_edits.connect(self._show_external_edits)
        self.mutation_job.worker.moveToThread(self.mutation_job.thread)
        delivery = JobDelivery(self.mutation_job)
        delivery.succeeded.connect(self._on_filename_mutation_finished)
        delivery.failed.connect(self._on_filename_mutation_failed)
        delivery.released.connect(self._on_filename_mutation_thread_finished)
        self._window.status_label.setText(
            f"Restoring {plural(len(receipt.plan.members), 'original filename')}…"
            + (f" · {SERVER_MODE_LABEL}" if remote else "")
        )
        self._window.library_actions_controller.update_library_actions()
        thread_lifetime.start_worker(self.mutation_job.thread, self.mutation_job.worker)
