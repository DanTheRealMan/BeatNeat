"""Preview and confirm Review writes on the lease-bound automation server."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event, Thread
from typing import TYPE_CHECKING, Any, Literal, cast

from PySide6.QtCore import QObject, Signal, Slot

from beatneat.application.backup_policy import backup_confirmation
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import (
    MutationManifest,
    SourceIdentity,
    deserialize_mutation_manifest,
    mutation_path_change_kind,
)
from beatneat.application.playlist_file_updates import playlist_documents_need_choice
from beatneat.audio.media import inspect_media
from beatneat.automation.approval_batch import ApprovalBatchTrack
from beatneat.automation.desktop_server import (
    LONG_PREVIEW_TIMEOUT_SECONDS,
    SERVER_MODE_LABEL,
    DesktopServer,
    DesktopServerRefused,
    DesktopServerUnavailable,
)
from beatneat.automation.move_after_tags import MOVE_ANYWAY
from beatneat.messages import current_catalog, using_catalog
from beatneat.ui import messages_review as run_words
from beatneat.ui import review_messages as words
from beatneat.ui.activity_strip import say_progress
from beatneat.ui.album_notes import year_document_note
from beatneat.ui.classical_credits import credit_details, credit_summary, has_credits
from beatneat.ui.conductor import conductor_details, conductor_summary
from beatneat.ui.disc_titles import disc_title_details, disc_title_summary
from beatneat.ui.join_status import display_status, left_out
from beatneat.ui.messages_write_safety import NAMES_QUESTION
from beatneat.ui.notices import show_notice
from beatneat.ui.playlist_file_confirmation import playlist_exception_dialog_fields
from beatneat.ui.playlists_left_words import playlists_left_words
from beatneat.ui.review_apply_repairs import (
    plans_from_preview,
    repair_rows,
    repair_sentence,
    repair_steps,
)
from beatneat.ui.review_items import (
    apply_backup_count,
    apply_change_rows,
    apply_steps,
    apply_summary,
    folder_rest_rows,
    other_files_text,
    sort_name_details,
    sort_name_summary,
    tag_version_warnings,
    undo_promise,
)
from beatneat.ui.review_run import check_run_approvals
from beatneat.ui.review_run import finished as run_finished
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.song_artists import song_artist_details, song_artist_summary
from beatneat.ui.window_jobs import WindowJob
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.db.writer_lease import LeaseHolder
    from beatneat.ui.main_window import MainWindow

# 0.8.65 (no silent refusals): an Apply or Undo asked while one runs on the server.
SERVER_JOB_WAITS = "Available when the Apply or Undo running on the background server finishes."
# 0.9.7: while a preview waits, how often (s) the server is asked whether it counts the recovery
# folder for it.
COUNT_POLL_SECONDS = 1.0


def server_recovery_count(status: Mapping[str, Any]) -> tuple[int, int] | None:
    """0.9.7: ``(files, folders)`` counted so far of the recovery folder a capacity check of the
    automation server waits for (its ``system.activity``), or None when none waits."""

    usage = status.get("recovery_usage")
    folders = usage.get("folders") if isinstance(usage, Mapping) else None
    for folder in folders if isinstance(folders, list) else ():
        if not isinstance(folder, Mapping) or not folder.get("waiting_checks"):
            continue
        counted = folder.get("counted_so_far")
        if not isinstance(counted, Mapping):
            continue
        files, listed = counted.get("files"), counted.get("folders")
        if isinstance(files, int) and isinstance(listed, int):
            return files, listed
    return None


def call_showing_recovery_count(
    writer: DesktopServer,
    operation: str,
    arguments: Mapping[str, object],
    progress: Progress | None,
) -> dict[str, Any]:
    """0.9.7: ``writer.call`` of a preview; while it waits, the server's count of the recovery
    folder for its capacity check goes to ``progress`` ("Counting the recovery folder… 12,400
    files so far · 2,000 folders") instead of a silent wait. The count is asked on a thread of
    its own, never the GUI thread."""

    if progress is None:
        return writer.call(operation, arguments, timeout=LONG_PREVIEW_TIMEOUT_SECONDS)
    finished = Event()
    catalog = current_catalog()

    def watch() -> None:
        shown: tuple[int, int] | None = None
        while not finished.wait(COUNT_POLL_SECONDS):
            try:
                counted = server_recovery_count(writer.status())
            except Exception:  # nosec B112 - a status that does not answer only shows nothing new
                continue
            if counted is None or counted == shown or finished.is_set():
                continue
            shown = counted
            with using_catalog(catalog):
                text = words.RECOVERY_COUNT_ACTIVE(
                    files=words.ACTIVITY_JOBS_SCOPE(n=counted[0]),
                    folders=words.LIBRARY_FOLDERS_COUNT(n=counted[1]),
                )
            progress(0, 0, text)

    Thread(target=watch, name="mp3-cleaner-server-recovery-count", daemon=True).start()
    try:
        return writer.call(operation, arguments, timeout=LONG_PREVIEW_TIMEOUT_SECONDS)
    finally:
        finished.set()


@dataclass(frozen=True, slots=True)
class _CoverChoice:
    path: Path
    keep_current: bool
    shown_picture: bytes | None


@dataclass(frozen=True, slots=True)
class _SavedCover:
    decision_id: str
    sha256: str
    label: str


@dataclass(frozen=True, slots=True)
class ServerApplyPreview:
    writer: DesktopServer
    operation: str
    arguments: dict[str, object]
    confirmation: WriteConfirmationSpec
    cover_choice: _CoverChoice | None = None
    unread_moves: tuple[str, ...] = ()
    scope: tuple[tuple[Path, str], ...] = ()
    approvals: dict[Path, tuple[str, SourceIdentity]] | None = None
    grouped: bool = False
    insufficient_space: bool = False
    approval_digest: str | None = None

    def same_write_as(self, fresh: ServerApplyPreview) -> bool:
        """The writer may now offer a different backup choice for the same exact write."""

        if self.operation != fresh.operation or self.writer is not fresh.writer:
            return False
        mine = {key: value for key, value in self.arguments.items() if key != "navidrome_unread"}
        if mine == fresh.arguments:
            return True
        original = self.arguments.get("confirmation_id")
        current = fresh.arguments.get("confirmation_id")
        if not isinstance(original, str) or not isinstance(current, str):
            return False
        if not (
            backup_confirmation(original, False) == current
            or backup_confirmation(current, False) == original
        ):
            return False
        expected = {**mine, "confirmation_id": current}
        if "source_removal_confirmation_id" in expected:
            if expected["source_removal_confirmation_id"] != original:
                return False
            expected["source_removal_confirmation_id"] = current
        return expected == fresh.arguments


@dataclass(frozen=True, slots=True)
class _ApprovalPreview:
    writer: DesktopServer
    arguments: dict[str, object]
    confirmation: WriteConfirmationSpec


@dataclass(frozen=True, slots=True)
class _RecordedApproval:
    writer: DesktopServer
    approvals: dict[Path, tuple[str, SourceIdentity]]


_APPROVAL_LABELS = {
    "title": "Title",
    "artist": "Artist",
    "album": "Album",
    "album_artist": "Album artist",
    "date": "Date",
    "genre": "Genre",
    "composer": "Composer",
    "producer": "Producer",
    "publisher": "Publisher",
    "track_number": "Track number",
    "track_total": "Track total",
    "disc_number": "Disc number",
    "disc_total": "Disc total",
}


def _approval_counts(answer: object, *keys: str) -> bool:
    return isinstance(answer, dict) and all(
        type(answer.get(key)) is int and answer[key] >= 0 for key in keys
    )


def _approval_confirmation(items: list[dict[str, Any]]) -> WriteConfirmationSpec:
    rows: list[ChangeRow] = []
    for item in items:
        path = Path(item["path"])
        approved = item["approved"]
        current = item["current"]
        cleared = set(item["cleared"])
        for key, label in _APPROVAL_LABELS.items():
            if key not in approved and key not in cleared:
                continue
            before = current.get(key)
            after = None if key in cleared else approved.get(key)
            if before != after or key in {"title", "artist"}:
                rows.append(
                    ChangeRow(
                        path.name, label, str(before or "—"), str(after or "—"), tooltip=str(path)
                    )
                )
        if approved.get("keep_current_filename"):
            rows.append(
                ChangeRow(path.name, "File name", path.name, "Keep current", tooltip=str(path))
            )
    pending = sum(item["needs_approval"] for item in items)
    scope = "one proposal" if pending == 1 else f"{pending:,} proposals"
    summary = (
        "Save the reviewed approval values. You will see a separate Apply preview "
        "before any file changes."
    )
    if len(items) > 1:
        summary += (
            " Several tracks use each proposal as shown; Keep choices apply to one track at a time."
        )
    return WriteConfirmationSpec(
        title=f"Approve {scope}?",
        summary=summary,
        scope=str(items[0]["path"]) if len(items) == 1 else f"{len(items):,} selected tracks",
        rows=tuple(rows),
        steps=(
            "Record the confirmed approvals.",
            "Prepare Apply from the exact recorded approvals.",
        ),
        confirm_label=words.APPROVE.text,
        kind="change",
    )


def _previewed_covers(preview: dict[str, Any], sources: set[Path]) -> dict[Path, _SavedCover]:
    """The exact pictures and decisions the server offered with this Apply."""

    raw = preview.get("saved_covers", [])
    covers: dict[Path, _SavedCover] = {}
    decisions: set[str] = set()
    if not isinstance(raw, list):
        raise ValueError("The server did not return the covers for this Apply.")
    for cover in raw:
        if not isinstance(cover, dict) or not isinstance(cover.get("path"), str):
            raise ValueError("The server did not return the exact covers for this Apply.")
        path = Path(cover["path"])
        decision = cover.get("decision_id")
        sha256 = cover.get("picture_sha256")
        if (
            path not in sources
            or path in covers
            or not isinstance(decision, str)
            or not decision
            or decision in decisions
            or not isinstance(sha256, str)
            or len(sha256) != 64
            or any(character not in "0123456789abcdef" for character in sha256)
        ):
            raise ValueError("The server did not return the exact covers for this Apply.")
        width, height = cover.get("width"), cover.get("height")
        size = (
            f" ({width} \u00d7 {height})"
            if type(width) is int and type(height) is int and width > 0 and height > 0
            else ""
        )
        covers[path] = _SavedCover(decision, sha256, f"Saved cover{size}")
        decisions.add(decision)
    return covers


def _review_confirmation(
    preview: dict[str, Any],
    manifests: Sequence[MutationManifest],
    covers: dict[Path, _SavedCover],
    *,
    keeping_current_cover: bool,
) -> WriteConfirmationSpec:
    # 0.8.61 (part repair-on-apply): the repairs the server runs first, before the tag changes.
    repairs = plans_from_preview(preview)
    rows: list[ChangeRow] = list(repair_rows(repairs, named=len(manifests) > 1))
    places = {
        Path(path): Path(target)
        for path, target in (preview.get("moves_after_navidrome") or {}).items()
    }
    for manifest in manifests:
        path = manifest.source.path
        inspected = inspect_media(path)
        if inspected.status == "error" or capture_source_identity(path) != manifest.source:
            raise ValueError("A selected file changed. Preview the current selection again.")
        cover = covers.get(path)
        rows.extend(
            apply_change_rows(
                path.name,
                inspected.metadata,
                manifest,
                cover_changes=manifest.artwork is not None,
                cover_detail=cover.label if cover is not None else None,
                place=places.get(path),
            )
        )
    rows.extend(folder_rest_rows(preview.get("moving_along") or ()))
    problems = [
        str(preview[key])
        for key in (
            "warning",
            "plex_note",
            "saved_covers_note",
            "media_server_warning",
            "navidrome_warning",
            "navidrome_wait_note",
            "navidrome_note",
        )
        if preview.get(key)
    ]
    problems.extend(preview.get("navidrome_unread_moves", ()))
    problems.extend(year_document_note(album) for album in preview.get("album_years") or ())
    if (preview.get("filename_numbered") or {}).get("ask") or any(
        change.get("ask") for change in preview.get("numbered_names", ())
    ):
        problems.append(NAMES_QUESTION())
    problems.extend(str(folder["message"]) for folder in preview.get("staying_files") or ())
    problems.extend(preview.get("folder_image_notes") or ())
    problems.extend(
        f"{Path(row['path']).name}: {row['reason']}"
        for row in preview.get("path_change_holds") or ()
    )
    if keeping_current_cover:
        problems.append("The current cover will be kept.")
    capacity = preview.get("recovery_capacity")
    if not isinstance(capacity, dict) or capacity.get("allowed") is not True:
        raise ValueError("The server could not verify enough recovery space for this Apply.")
    if capacity.get("low_disk_warning") and capacity.get("message"):
        problems.append(str(capacity["message"]))
    for refusal in preview.get("refused", ()):
        if isinstance(refusal, dict):
            # 0.8.61: the refusal's own words (a damaged file's reason), not its code.
            name = Path(str(refusal.get("path"))).name
            reason = str(refusal.get("message") or refusal.get("reason"))
            problems.append(left_out(name, reason))
    count = len(manifests)
    scope = "1 approved proposal" if count == 1 else f"{count:,} approved proposals"
    path_changes = tuple(mutation_path_change_kind(manifest) for manifest in manifests)
    retained = preview.get("backup_retained") is True
    kept = apply_backup_count(manifests, retained)
    problems.extend(tag_version_warnings(manifests))
    return WriteConfirmationSpec(
        title=f"Apply {scope}?",
        summary=apply_summary(
            manifests,
            renames=path_changes.count("rename")
            + sum(path.parent == place.parent for path, place in places.items()),
            moves=path_changes.count("move")
            + sum(path.parent != place.parent for path, place in places.items()),
            retain_backup=retained,
            show_backup_size=any(
                m.managed_values.disc_title is not None
                or m.managed_values.sort_names is not None
                or m.managed_values.song_artists is not None
                or m.managed_values.conductor is not None
                or has_credits(m)
                for m in manifests
            ),
            cover_paths=covers,
        )
        + disc_title_summary(manifests)
        + sort_name_summary(manifests)
        + song_artist_summary(manifests)
        + conductor_summary(manifests)
        + credit_summary(manifests)
        + repair_sentence(repairs),
        scope=str(manifests[0].source.path) if count == 1 else scope,
        rows=tuple(rows),
        other_files=other_files_text(
            preview.get("moving_along") or (), preview.get("staying_files") or ()
        ),
        steps=(
            *disc_title_details(manifests),
            *repair_steps(repairs),
            *sort_name_details(manifests),
            *song_artist_details(manifests),
            *conductor_details(manifests),
            *credit_details(manifests),
            *apply_steps(
                manifests[0].backup_path.parent.parent,
                retain_backup=kept == count,
                batch=count > 1,
                mixed=0 < kept < count or bool(covers and not retained),
            ),
        ),
        **playlist_exception_dialog_fields(
            preview.get("playlist_problems", ()),
            tuple(problems),
            preview.get("playlist_notes", ()),
        ),
        reversibility=(
            words.APPLY_RETAINED_SERVER()
            if kept == count
            else undo_promise(kept + len(covers), count)
        ),
        confirm_label=words.DIALOG_APPLY_CHANGES.text,
        optional_choice=MOVE_ANYWAY if places else "",
    )


class ServerReviewApply(QObject):
    """Keep the authenticated preview, its source-removal consent and Execute together."""

    controls_changed = Signal(bool)
    # 0.9.13: the run as the server last described it (read on the follower's thread).
    _described = Signal(object)

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._window = window
        self._catalog = current_catalog()
        self._task = TaskRunner(self)
        self._closing = Event()
        self._stop_requested = Event()
        self._task.succeeded.connect(self._finished)
        self._task.failed.connect(self._failed)
        self._task.progress.connect(self._progress)
        self._paths: tuple[Path, ...] = ()
        self._cover_undo: str | None = None
        self._selections: tuple[tuple[Path, str], ...] = ()
        self._reviewed: Callable[[], bool] | None = None
        self._still_apply_scope: Callable[[], bool] | None = None
        self._approval_recorded = False
        self._shows_progress = False
        self._queue_preview: Callable[[ServerApplyPreview], None] | None = None
        self._queue_recorded: Callable[[], None] | None = None
        self._queue_failed: Callable[[str], None] | None = None
        self.job: WindowJob[QObject] = WindowJob(
            "server_review_apply",
            label="Applying Review changes on the background server",
            busy=lambda: self._task.busy,
            unit="files",
        )
        window.register_tool_job(self.job)
        window.review_page.review_progress.stop_requested.connect(self.request_stop)
        window.review_page.review_progress.cancel_requested.connect(self.request_stop)
        self.controls_changed.connect(self._set_cancellable)
        self._described.connect(self._follow)

    def busy(self) -> bool:
        return bool(self._paths) or self._task.busy

    def recording_approval(self) -> bool:
        return self._task.phase == "approve"

    def _capture_visible_cover(
        self, selections: tuple[tuple[Path, str], ...]
    ) -> _CoverChoice | None:
        selection = self._window.review_selection
        path = selection.review_path
        if (
            path is None
            or (path, selection.candidate_id) not in selections
            or selection.artwork_candidate is None
        ):
            return None
        picture = selection.artwork_payload
        return _CoverChoice(
            path,
            self._window.review_page.keep_current_artwork_checkbox.isChecked(),
            None if picture is None else picture.data,
        )

    def start(
        self,
        selections: tuple[tuple[Path, str], ...],
        *,
        approvals: tuple[ApprovalBatchTrack, ...] | None = None,
        use_visible_cover: bool = False,
        still_reviewed: Callable[[], bool] | None = None,
        still_apply_scope: Callable[[], bool] | None = None,
        when_confirmed: Callable[[ServerApplyPreview], None] | None = None,
        when_recorded: Callable[[], None] | None = None,
        when_refused: Callable[[str], None] | None = None,
    ) -> None:
        # 0.8.65 (no silent refusals): each refusal says why; before, these did nothing, or
        # said the writer changed whatever held the Apply back. A queued Apply hears it too.
        if not selections or self.busy():
            message = SERVER_JOB_WAITS if self.busy() else run_words.RUN_SELECT()
            self._status(message)
            if when_refused is not None:
                when_refused(message)
            return
        holder = self._window.writer_lease_controller.tool_server_holder()
        if holder is None:
            message = self._no_server_reason("Open a fresh Review preview.")
            self._status(message)
            if when_refused is not None:
                when_refused(message)
            return
        self._queue_preview, self._queue_recorded, self._queue_failed = (
            when_confirmed,
            when_recorded,
            when_refused,
        )
        self._selections = selections
        self._paths = tuple(path for path, _candidate in selections)
        self._reviewed = still_reviewed
        self._still_apply_scope = still_apply_scope
        self.job.begin(len(selections))
        if approvals is not None:
            self._running("Preparing the exact Review approval.")
            self._task.start(
                "approval_preview",
                lambda _progress: self._preview_approvals(self._connect(holder), approvals),
            )
        else:
            cover_choice = self._capture_visible_cover(selections) if use_visible_cover else None
            self._running(run_words.RUN_CHECK(), title=run_words.RUN_CHECK())
            self._task.start(
                "preview",
                lambda progress: self._preview(
                    self._connect(holder), selections, cover_choice=cover_choice, progress=progress
                ),
            )

    def start_approve_all(self, holder: LeaseHolder) -> None:
        if self.busy():
            self._status("Wait for the current Review request to finish.")
            return

        def work(_progress: Progress) -> tuple[DesktopServer, dict[str, Any]]:
            writer = self._connect(holder)
            try:
                data = writer.call(
                    "review.approve_all.preview", {}, timeout=LONG_PREVIEW_TIMEOUT_SECONDS
                )
            except DesktopServerRefused as error:
                if error.status not in {400, 404, 422}:
                    raise
                raise ValueError(
                    "Update the background server to use Approve all from this window. "
                    "You can continue reviewing until the server is updated."
                ) from error
            return writer, data

        self.job.begin(None)
        self._running("Reading eligible proposals.", title="Approve all")
        self._task.start("approve_all_preview", work)

    def start_confirmed(
        self,
        preview: ServerApplyPreview,
        selections: tuple[tuple[Path, str], ...],
        report_refusal: Callable[[str], None],
    ) -> None:
        """Execute the earlier confirmation only if the current server returns the same plan."""
        holder = self._window.writer_lease_controller.tool_server_holder()
        if holder is None or self.busy():
            report_refusal("The database writer changed. The approval stays in Approved.")
            return
        self._paths = tuple(path for path, _candidate in selections)
        self._selections = selections
        self._queue_failed = report_refusal
        self.job.begin(len(selections))
        self._running("Checking the confirmed Apply.")

        def apply(progress: Progress) -> object:
            try:
                if preview.grouped or preview.arguments.get("navidrome_write_now") is True:
                    # Rebuild the exact multi-part choice, including a one-run change
                    # to tag history, not the user's standing backup preference.
                    fresh = self._preview(
                        preview.writer,
                        selections,
                        cover_choice=preview.cover_choice,
                        write_now=preview.arguments.get("navidrome_write_now") is True,
                        use_history=preview.arguments.get("use_history") is True,
                        approvals=preview.approvals,
                    )
                else:
                    fresh = self._preview(
                        preview.writer, selections, cover_choice=preview.cover_choice
                    )
            except DesktopServerRefused as error:
                if error.status != 400:
                    raise
                raise ValueError(
                    "Apply was dropped because the confirmed Review plan is no longer available. "
                    "Open Review and check the current proposal again."
                ) from error
            if not preview.same_write_as(fresh):
                raise ValueError(
                    "Review changed while Apply was queued. The approval stays in Approved."
                )
            return self._run_review(preview.writer, preview.operation, preview.arguments, progress)

        self._task.start("apply", apply)

    def _connect(self, holder: LeaseHolder) -> DesktopServer:
        writer = self._window.writer_lease_controller.connect_tool_server(expected_holder=holder)
        if writer is None:
            raise DesktopServerUnavailable(
                "The write access changed meanwhile. Open a fresh preview."
            )
        if blocked := writer.review_request_blocker():
            raise ValueError(blocked)
        return writer

    def _preview_approvals(
        self, writer: DesktopServer, approvals: tuple[ApprovalBatchTrack, ...]
    ) -> _ApprovalPreview:
        payload = {"selections": [choice.model_dump(mode="json") for choice in approvals]}
        result = writer.call(
            "review.approvals.batch.preview", payload, timeout=LONG_PREVIEW_TIMEOUT_SECONDS
        )
        confirmation = result.get("confirmation_id")
        items = result.get("items")
        if (
            not isinstance(confirmation, str)
            or not isinstance(items, list)
            or len(items) != len(approvals)
            or any(
                item.get("path") != str(choice.path)
                or item.get("candidate_id") != choice.candidate_id
                or item.get("needs_approval") != choice.needs_approval
                for item, choice in zip(items, approvals, strict=True)
            )
        ):
            raise ValueError("The server did not return the exact selected proposals.")
        return _ApprovalPreview(
            writer, {**payload, "confirmation_id": confirmation}, _approval_confirmation(items)
        )

    def _record_approvals(
        self, preview: _ApprovalPreview, selections: tuple[tuple[Path, str], ...]
    ) -> _RecordedApproval:
        result = preview.writer.call(
            "review.approvals.batch.record", preview.arguments, timeout=LONG_PREVIEW_TIMEOUT_SECONDS
        )
        recorded = result.get("approvals")
        if (
            not isinstance(recorded, list)
            or len(recorded) != len(selections)
            or any(
                row.get("path") != str(path)
                or row.get("candidate_id") != candidate_id
                or not isinstance(row.get("approval_id"), str)
                or not row["approval_id"]
                or type(row.get("size_bytes")) is not int
                or type(row.get("modified_time_ns")) is not int
                or not isinstance(row.get("sha256"), str)
                for row, (path, candidate_id) in zip(recorded, selections, strict=True)
            )
        ):
            raise ValueError("The server did not verify the recorded approval IDs. Check Activity.")
        return _RecordedApproval(
            preview.writer,
            {
                Path(row["path"]): (
                    row["approval_id"],
                    SourceIdentity(
                        path=Path(row["path"]),
                        size_bytes=row["size_bytes"],
                        modified_time_ns=row["modified_time_ns"],
                        sha256_hex=row["sha256"],
                    ),
                )
                for row in recorded
            },
        )

    def undo(
        self,
        operation: Literal["review.undo", "review.bulk_undo", "artwork.undo"],
        operation_id: str,
        paths: tuple[Path, ...],
        holder: LeaseHolder,
        *,
        navidrome_write_now: bool = False,
    ) -> None:
        if not paths:
            self._status("Nothing to undo: the operation names no file.")
            return
        if self.busy():
            # 0.8.65 (no silent refusals): before, Undo did nothing while another job ran.
            self._status(SERVER_JOB_WAITS)
            return
        self._paths = paths
        self._cover_undo = operation_id if operation == "artwork.undo" else None
        self.job.begin(len(paths))
        self._running("Restoring the confirmed backup.", title="Undoing Review changes")

        def work(progress: Progress) -> dict[str, Any]:
            writer = self._window.writer_lease_controller.connect_tool_server(
                expected_holder=holder
            )
            if writer is None:
                raise DesktopServerUnavailable("The database writer changed. Open Undo again.")
            arguments: dict[str, object] = {"operation_id": operation_id}
            if navidrome_write_now and operation != "artwork.undo":
                arguments["navidrome_write_now"] = True
            return self._run_review(writer, operation, arguments, progress)

        self._task.start("undo", work)

    def _preview(
        self,
        writer: DesktopServer,
        selections: tuple[tuple[Path, str], ...],
        *,
        approvals: dict[Path, tuple[str, SourceIdentity]] | None = None,
        cover_choice: _CoverChoice | None = None,
        write_now: bool = False,
        use_history: bool = False,
        expected_approvals: str | None = None,
        progress: Progress | None = None,
    ) -> ServerApplyPreview:
        paths = tuple(path for path, _candidate in selections)
        bulk = len(selections) > 1
        arguments: dict[str, object] = (
            {"selections": [{"path": str(path), "candidate_id": cid} for path, cid in selections]}
            if bulk
            else {"path": str(paths[0]), "candidate_id": selections[0][1]}
        )
        if write_now:
            arguments["navidrome_write_now"] = True
        if use_history:
            arguments["use_history"] = True
        preview = call_showing_recovery_count(
            writer,
            "review.apply.bulk_preview" if bulk else "review.apply.preview",
            arguments,
            progress,
        )
        if preview.get("writable") is False:
            refusal = preview.get("write_refusal") or {}
            raise ValueError(str(refusal.get("message") or "This file is not ready to apply."))
        if expected_approvals is not None and (
            preview.get("choice", {}).get("approvals") != expected_approvals
        ):
            raise ValueError("A recorded approval or its file changed. Review it again.")
        if "choice" in preview and bulk:
            from beatneat.ui.review_run import prepared

            if approvals is not None:
                check_run_approvals(preview, paths, approvals)
            with using_catalog(self._catalog):
                run = prepared(
                    [{"path": str(path), "candidate_id": cid} for path, cid in selections],
                    preview,
                    keep=cover_choice.path if cover_choice and cover_choice.keep_current else None,
                )
            return ServerApplyPreview(
                writer,
                "review.apply.bulk_execute",
                {**arguments, **run.arguments},
                run.prompt,
                cover_choice,
                scope=selections,
                approvals=approvals,
                grouped=True,
                insufficient_space=run.insufficient_space,
                approval_digest=preview["choice"].get("approvals"),
            )
        serial = preview.get("confirmation_manifests")
        confirmation = preview.get("confirmation_id")
        if not isinstance(confirmation, str) or not isinstance(serial, list) or not serial:
            raise ValueError("The server did not supply a complete Review confirmation.")
        manifests = tuple(
            deserialize_mutation_manifest(
                json.dumps(each, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
            for each in serial
        )
        sources = {manifest.source.path for manifest in manifests}
        if not sources <= set(paths) or len(sources) != len(manifests):
            raise ValueError("The server preview did not keep the exact Review selection.")
        if (
            approvals is not None
            and {
                manifest.source.path: (manifest.decision_id, manifest.source)
                for manifest in manifests
            }
            != approvals
        ):
            raise ValueError("A recorded approval or its file changed. Review it again.")
        from beatneat.automation.move_after_tags import unread_move_preview

        names = preview.get("navidrome_unread_moves", [])
        if (
            not isinstance(names, list)
            or any(not isinstance(name, str) for name in names)
            or not set(names) <= {str(path) for path in sources}
            or len(names) != len(set(names))
            or preview.get("navidrome_write_now", False) is not write_now
            or (write_now and not names)
            or (
                names
                and preview.get("navidrome_wait_note")
                != unread_move_preview(map(Path, names), len(sources), write_now)[
                    "navidrome_wait_note"
                ]
            )
        ):
            raise ValueError(
                "The server did not confirm the songs waiting for Navidrome. Preview again."
            )
        covers = _previewed_covers(preview, sources)
        withdrawn: list[str] = []
        keeping_current_cover = cover_choice is not None and cover_choice.keep_current
        if cover_choice is not None:
            cover = covers.get(cover_choice.path)
            if cover_choice.keep_current:
                if cover is not None:
                    withdrawn.append(cover.decision_id)
                    del covers[cover_choice.path]
            elif cover is None:
                raise ValueError(
                    str(preview.get("saved_covers_note") or "Approve it first to save this cover.")
                )
            elif (
                cover_choice.shown_picture is None
                or hashlib.sha256(cover_choice.shown_picture).hexdigest() != cover.sha256
            ):
                raise ValueError("Approve it first to save this cover.")
        payload = {
            **arguments,
            "confirmation_id": confirmation,
            "saved_cover_decisions": [cover.decision_id for cover in covers.values()],
        }
        if withdrawn:
            payload["withdraw_saved_cover_decisions"] = withdrawn
        if any(manifest.requires_source_removal for manifest in manifests):
            removal = preview.get("source_removal_confirmation_id")
            if not isinstance(removal, str):
                raise ValueError("The server did not supply a confirmation for the planned move.")
            payload["source_removal_confirmation_id"] = removal
        exception = preview.get("playlist_exception_confirmation_id")
        if isinstance(exception, str):
            payload["playlist_exception_confirmation_id"] = exception
        elif playlist_documents_need_choice(preview.get("playlist_problems") or ()):
            # 0.8.64: a library folder the search could not look in asks for no choice.
            raise ValueError("The server did not supply a confirmation for the playlist problems.")
        # This worker starts outside the viewer's catalog. Only the prompt is display text.
        with using_catalog(self._catalog):
            prompt = _review_confirmation(
                preview, manifests, covers, keeping_current_cover=keeping_current_cover
            )
        return ServerApplyPreview(
            writer,
            "review.apply.bulk_execute" if bulk else "review.apply.execute",
            payload,
            prompt,
            cover_choice,
            tuple(names),
            tuple(pair for pair in selections if pair[0] in sources),
            {m.source.path: (m.decision_id, m.source) for m in manifests},
        )

    def _still_selected(self) -> bool:
        if self._queue_preview is not None:
            return not self._window._safe_mode
        if self._still_apply_scope is not None:
            return not self._window._safe_mode and self._still_apply_scope()
        targets = self._window.review_approvals_controller.selected_review_targets()
        return (
            tuple((target.path, target.candidate_id) for target in targets) == self._selections
            and self._window.review_page.review_inline_values.target is None
            and not self._window._safe_mode
            and (
                len(targets) != 1
                or self._window.review_approvals_controller.selected_approval_server_blocker(1)
                is None
            )
        )

    @Slot(str, object)
    def _finished(self, phase: str, value: object) -> None:
        if phase == "approve_all_preview":
            if (
                not isinstance(value, tuple)
                or len(value) != 2
                or not _approval_counts(
                    value[1], "proposal_count", "date_change_count", "skipped_count"
                )
                or not isinstance(value[1].get("confirmation_id"), str)
                or not value[1]["confirmation_id"]
            ):
                self._settled("Could not read the approval preview. Check Activity.")
                return
            writer, approval_set = cast("tuple[DesktopServer, dict[str, Any]]", value)
            count = int(approval_set["proposal_count"])
            if not count:
                self._settled("No eligible proposals are waiting for approval.")
                return
            notes = []
            if approval_set.get("own_edit_count"):
                from beatneat.ui.messages_review import OWN_EDIT_COUNT

                notes.append(OWN_EDIT_COUNT(n=approval_set["own_edit_count"]))
            # 0.9.10: an older server sends no spellings.
            if approval_set.get("respelled_artist_count"):
                notes.append(
                    words.QUEUE_ALL_ARTIST(
                        n=approval_set["respelled_artist_count"],
                        artist=approval_set["respelled_artist"],
                    )
                )
            if approval_set["date_change_count"]:
                notes.append("Where a more precise file date is available, keep it.")
            if approval_set["skipped_count"]:
                notes.append(f"{approval_set['skipped_count']:,} other proposals stay in Review.")
            spec = WriteConfirmationSpec(
                title="Approve all proposals",
                summary=f"Approve {count:,} eligible proposals?",
                rows=(),
                steps=tuple(notes),
                confirm_label=words.APPROVE(),
                eyebrow="Records Review decisions",
                kind="change",
            )
            if not confirm_write(self._window, spec):
                self._settled("Approval cancelled.")
                return
            self._running("Recording unchanged approvals.", title="Approve all")
            self._task.start(
                "approve_all",
                lambda progress: self._run_review(
                    writer,
                    "review.approve_all.confirmed",
                    {"confirmation_id": approval_set["confirmation_id"]},
                    progress,
                ),
            )
            return
        if phase == "approve_all":
            result = value if isinstance(value, dict) else {}
            if result.get("status") == "preview_expired":
                self._settled("The approval preview expired. Open Approve all again.")
                return
            stopped = result.get("status") == "stopped"
            if not stopped and (
                result.get("cancelled") is True or result.get("status") == "cancelled"
            ):
                self._settled("The server cancelled the Review request.")
                return
            tracks = result.get("changed_tracks", [])
            if (
                (not stopped and result.get("status") != "completed")
                or not _approval_counts(result, "approved", "changed")
                or not isinstance(tracks, list)
                or not all(isinstance(track, str) for track in tracks)
                or len(tracks) != result["changed"]
            ):
                self._settled("Could not verify the approvals. Check Activity.")
                return
            message = f"{result['approved']:,} approved."
            if stopped:
                message = f"Approval stopped. {message} Open Approve all again for the rest."
            if changed := result["changed"]:
                message += f" {changed:,} changed meanwhile and wait in Review."
                detail = show_notice("box", self._window)
                detail.setWindowTitle("Changed Review proposals")
                detail.setText(message)
                why = {row["path"]: row["message"] for row in result.get("left_out", ())}
                detail.setDetailedText(
                    "\n".join(f"{one}: {why[one]}" if one in why else one for one in tracks)
                )
                detail.open()
            self._window.tools_wiring.after_tool_write("review_approval")
            self._settled(message)
            return
        if phase == "approval_preview":
            approval = cast(_ApprovalPreview, value)
            confirmed = self._reviewed
            if not self._still_selected() or confirmed is None or not confirmed():
                self._settled("The Review choices changed. Preview approval again.")
                return
            # The worker prepared the preview outside the UI's language context.
            prompt = replace(approval.confirmation, confirm_label=words.APPROVE())
            if not confirm_write(self._window, prompt):
                self._settled("Approval cancelled.")
                return
            if not self._still_selected() or not confirmed():
                self._settled("The Review choices changed during confirmation.")
                return
            scope = self._selections
            self._running("Recording your confirmed Review approval.")
            self._task.start("approve", lambda _progress: self._record_approvals(approval, scope))
            return
        if phase == "approve":
            recorded = cast(_RecordedApproval, value)
            self._approval_recorded = True
            if self._queue_recorded is not None:
                self._queue_recorded()
            if not self._still_selected():
                self._settled("Approved. The Review selection changed before Apply.")
                return
            scope = self._selections
            self._running(run_words.RUN_CHECK(), title=run_words.RUN_CHECK())
            self._task.start(
                "preview",
                lambda progress: self._preview(
                    recorded.writer, scope, approvals=recorded.approvals, progress=progress
                ),
            )
            return
        if phase == "preview":
            preview = cast(ServerApplyPreview, value)
            if not self._still_selected():
                self._settled("The Review selection changed. Preview it again.")
                return
            if preview.unread_moves and not preview.arguments.get("navidrome_write_now"):
                from beatneat.ui.navidrome_tag_choice import ask_unread_moves

                choice = ask_unread_moves(
                    self._window,
                    preview.unread_moves,
                    len(preview.scope),
                    can_exclude=self._queue_preview is None,
                )
                if choice == "cancel" or not self._still_selected():
                    self._settled("Apply cancelled. No files changed.")
                    return
                if choice in {"write", "exclude"}:
                    omit = set(preview.unread_moves) if choice == "exclude" else set()
                    remaining = tuple(pair for pair in preview.scope if str(pair[0]) not in omit)
                    if not remaining or (omit and self._queue_preview is not None):
                        self._settled("Review the selection again. No files changed.")
                        return
                    approved = (
                        None
                        if preview.approvals is None
                        else {
                            path: receipt
                            for path, receipt in preview.approvals.items()
                            if str(path) not in omit
                        }
                    )
                    self._running(run_words.RUN_CHECK(), title=run_words.RUN_CHECK())
                    self._task.start(
                        "preview",
                        lambda progress: self._preview(
                            preview.writer,
                            remaining,
                            approvals=approved,
                            cover_choice=preview.cover_choice,
                            write_now=choice == "write",
                            progress=progress,
                        ),
                    )
                    return
            move_anyway: list[bool] = []
            prompt = preview.confirmation
            again: list[frozenset[str]] = []
            if not preview.grouped:
                prompt = replace(prompt, confirm_label=words.DIALOG_APPLY_CHANGES())
            accepted = confirm_write(
                self._window, prompt, on_choice=move_anyway.append, on_preview_again=again.append
            )
            if again or (accepted and preview.insufficient_space):
                if not preview.approval_digest:
                    self._settled("The server did not supply a complete Review confirmation.")
                    return
                self._running(run_words.RUN_CHECK(), title=run_words.RUN_CHECK())
                self._task.start(
                    "preview",
                    lambda progress: self._preview(
                        preview.writer,
                        preview.scope,
                        cover_choice=preview.cover_choice,
                        write_now=bool(preview.arguments.get("navidrome_write_now")),
                        approvals=preview.approvals,
                        use_history=True,
                        expected_approvals=preview.approval_digest,
                        progress=progress,
                    ),
                )
                return
            if not accepted:
                self._settled(
                    "Approved. Apply was cancelled; nothing was written."
                    if self._approval_recorded
                    else "Apply cancelled. No files changed."
                )
                return
            if not self._still_selected():
                self._settled("The Review selection changed during confirmation. Preview again.")
                return
            if any(move_anyway):
                preview = replace(
                    preview, arguments={**preview.arguments, "navidrome_unread": "move"}
                )
            if self._queue_preview is not None:
                send_confirmed = self._queue_preview
                self._queue_preview = self._queue_failed = None
                self._settled("Apply confirmed. The queued job will start when it can.")
                send_confirmed(preview)
                return
            self._running("Applying the confirmed changes.", title="Applying Review changes")
            self._task.start(
                "apply",
                lambda progress: self._run_review(
                    preview.writer, preview.operation, preview.arguments, progress
                ),
            )
            return
        if isinstance(value, dict) and value.get("chunk_run_id") and "written" in value:
            self._window.tools_wiring.after_tool_write("review_apply")
            self._settled(run_finished(value))
            return
        if isinstance(value, dict) and isinstance(stopped := value.get("stopped"), dict):
            kept = stopped.get("kept") or ()
            self._window.tools_wiring.after_tool_write("review_apply")
            message = str(value.get("message") or "Bulk Apply stopped.")
            self._settled(message)
            if kept:
                self._window.review_page.review_action_status.setToolTip(
                    display_status(message)
                    + "\n\n"
                    + "\n".join(str(item["target"]) for item in kept)
                )
            return
        if isinstance(value, dict) and (
            value.get("cancelled") or value.get("status") == "cancelled"
        ):
            self._settled(str(value.get("message") or "The server cancelled the Review request."))
            return
        if not isinstance(value, dict) or not value.get("operation_id"):
            self._settled("The operation finished without a verified receipt. Check Activity.")
            return
        self._approval_recorded = False
        self._window.tools_wiring.after_tool_write("review_apply")
        if phase == "undo":
            from beatneat.ui import plex_undo
            from beatneat.ui.messages_tools_plex import PLEX_UNDO_RESULT

            pairs = plex_undo.restored_pairs(value)
            if (
                not pairs
                and self._cover_undo
                and value.get("parent_operation_id") == self._cover_undo
                and len(self._paths) == 1
            ):
                pairs = ((self._paths[0], self._paths[0]),)
            note, compare = plex_undo.after_restore(self._window, pairs)
            if compare:
                self._window.shell.announce(
                    PLEX_UNDO_RESULT(), note, view=compare, view_label=plex_undo.compare_label()
                )
            self._settled(
                "Undo finished. Activity has the verified restoration."
                + note
                + "".join(
                    f" {value[key]}"
                    for key in ("saved_covers_note", "navidrome_note")
                    if value.get(key)
                )
                + (f" {playlists}" if (playlists := playlists_left_words([value])) else "")
            )
            return
        moves = value.get("navidrome_moves") or {}
        self._settled(
            "Apply finished. Activity has the verified receipt and Undo."
            + (f" {moves['message']}" if moves.get("message") else "")
        )

    @Slot()
    def request_stop(self) -> None:
        if self._task.phase in {"apply", "undo", "approve_all"}:
            self._stop_requested.set()

    def _run_review(
        self,
        writer: DesktopServer,
        operation: str,
        arguments: dict[str, object],
        progress: Progress,
    ) -> dict[str, Any]:
        def observe(run: Mapping[str, Any]) -> None:
            controls = run.get("controls") or {}
            self.controls_changed.emit(bool(controls.get("cancel")))
            self._described.emit(run.get("progress") or {})

        try:
            return writer.run_operation(
                operation,
                arguments,
                progress=progress,
                on_document=observe,
                control=lambda: "cancel" if self._stop_requested.is_set() else None,
                reconnect_while=lambda: not self._closing.is_set(),
                identified_review=True,
            )
        finally:
            self._described.emit({})  # the next step has no run of its own yet

    @Slot(object)
    def _follow(self, progress: object) -> None:
        """0.9.13: the job's line says what the run does or waits for, in the server's words."""

        if isinstance(progress, dict) and not self._closing.is_set():
            self.job.follow_progress(progress)

    @Slot(str, int, int, str)
    def _progress(self, _phase: str, done: int, total: int, text: str) -> None:
        self.job.advance(done, total if total > 0 else None)
        self._running(text)
        if self._shows_progress:
            line = self._window.review_page.review_progress
            line.set_progress(done, total)

    @Slot(bool)
    def _set_cancellable(self, allowed: bool) -> None:
        if not self._closing.is_set() and self._shows_progress and self._task.busy:
            self._window.review_page.review_progress.set_cancellable(
                allowed,
                server_apply=self._task.phase == "apply",
                server_approvals=self._task.phase == "approve_all",
            )

    @Slot(str, str)
    def _failed(self, _phase: str, message: str) -> None:
        if _phase == "undo" and "Undo the rest when Navidrome answers." in message:
            self._window.tools_wiring.after_tool_write("review_apply")
        refused = self._queue_failed if self._queue_preview is None else None
        self._settled(f"Approved. {message}" if self._approval_recorded else message)
        if refused is not None:
            refused(message)

    def _settled(self, message: str) -> None:
        refused = self._queue_failed if self._queue_preview is not None else None
        self._queue_preview = self._queue_recorded = self._queue_failed = None
        self.job.release()
        self._stop_requested.clear()
        if self._shows_progress:
            self._window.review_page.review_progress.finish()
            self._shows_progress = False
        self._paths = ()
        self._selections = ()
        self._reviewed = None
        self._still_apply_scope = None
        if self._approval_recorded:
            self._approval_recorded = False
            self._window.tools_wiring.after_tool_write("review_approval")
        self._status(message)
        if refused is not None:
            refused(message)

    def _running(self, text: str, *, title: str | None = None) -> None:
        say_progress(self._window.status_label, f"{SERVER_MODE_LABEL} · {text}")
        line = self._window.review_page.review_progress
        if self._shows_progress and (title is None or line.title == title):
            line.set_step(text)
        elif self._shows_progress or not line.busy:
            self.job.label = title or "Applying Review changes"
            line.start(self.job.label, text)
            self._shows_progress = True

    def _no_server_reason(self, then: str) -> str:
        """0.8.65 (no silent refusals): why the automation server can't take this now."""

        window = self._window
        if window._safe_mode:
            return "Media writes are disabled in Safe Mode."
        if window.database_writer_state == "ready":
            return f"This window holds writing now. {then}"
        label = window.writer_lease_controller.database_refusal_label()
        return f"The background server isn't writing ({label}). {then}"

    def _status(self, text: str) -> None:
        shown = display_status(text)
        self._window.status_label.setText(shown)
        self._window.review_page.review_action_status.setText(shown)

    def shutdown(self) -> None:
        self._closing.set()
        self._queue_preview = self._queue_recorded = self._queue_failed = None
        if self._task.phase in {"preview", "approval_preview"}:
            self._task.leave_read()
        else:
            self._task.close()
