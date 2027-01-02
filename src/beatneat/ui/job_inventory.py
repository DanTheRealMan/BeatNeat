"""The inventory of the desktop's long jobs (0.8.22, 0.8.61): where each runs and what it can do.

Every long-running operation or tool has Start, Pause, Continue and Cancel (0.8.61: no Stop,
never "Restart"), and shows "X of Y files done · N%" against the whole scope with an estimated
time left. This table is the one list of the main window's long jobs (``WindowJob``s on the job
base, ``ui/window_jobs.py``): which controller owns each, the place its controls show
(``ui/job_controls.py``), and what its controls can do. The columns keep their 0.8.22 names:
``pause`` (it can hold its worker between items), ``stop`` (it can end at a safe point: Cancel
there, and with ``continue_after_stop`` a Pause that keeps its work for Continue), and
``continue_after_stop`` (Continue starts the rest after such a Pause). A row with neither is one
step that can't pause or be cancelled part-way; its tooltips say why.
``tests/ui/test_v08xs_job_controls.py`` runs every entry with a fake slow worker, and checks
that each controller's job matches its row; the activity strip shows every job, in
``STRIP_JOB_KEYS`` order. The tools' audits outside the job base (the Tools page) share the
same labels through ``ui/audit_controls.py`` (``TOOL_AUDITS``). 0.8.62: Read cover facts is an
operation run on the job base (``TOOL_JOBS``), so its Pause is kept for Continue after a restart.
0.8.64: the check of every library folder for new playlists (``ui/playlist_check_controller.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

type JobPlace = Literal["library", "review", "duplicates", "settings"]


@dataclass(frozen=True, slots=True)
class LongJob:
    """One long job of the main window."""

    key: str
    # The window attribute of the controller that owns it, and the job's attribute there.
    controller: str
    attribute: str
    place: JobPlace
    pause: bool
    stop: bool
    continue_after_stop: bool
    # The scope is counted before the work starts (False: counted as it goes, or one step).
    total_known: bool

    @property
    def keeps_on_pause(self) -> bool:
        """0.8.61: Pause ends the work at a safe point and keeps it for Continue."""

        return self.stop and self.continue_after_stop

    @property
    def cancel(self) -> bool:
        """0.8.61: Cancel can end it part-way (and discard its progress)."""

        return self.stop


LONG_JOBS: Final[tuple[LongJob, ...]] = (
    LongJob("scan", "scan_controller", "job", "library", True, True, True, True),
    LongJob(
        "library_coverage", "scan_controller", "coverage_job", "library", True, True, True, False
    ),
    LongJob("fingerprint", "fingerprint_controller", "job", "library", True, True, True, True),
    LongJob(
        "identification", "identification_controller", "job", "library", True, True, True, True
    ),
    LongJob(
        "audio_integrity",
        "audio_tools_controller",
        "integrity_job",
        "library",
        True,
        True,
        True,
        True,
    ),
    LongJob(
        "frame_repair",
        "audio_tools_controller",
        "frame_repair_job",
        "library",
        False,
        False,
        False,
        False,
    ),
    LongJob(
        "library_processing",
        "library_processing_controller",
        "job",
        "library",
        True,
        True,
        True,
        True,
    ),
    LongJob("full_auto", "full_auto_controller", "job", "library", True, True, True, True),
    LongJob(
        "full_auto_undo", "full_auto_controller", "undo_job", "library", False, False, False, False
    ),
    LongJob(
        "exact_duplicate",
        "look_alikes_controller",
        "exact_job",
        "duplicates",
        False,
        True,
        False,
        False,
    ),
    LongJob(
        "library_delete", "library_delete_controller", "job", "library", True, True, True, True
    ),
    LongJob(
        "auto_deduplicate",
        "look_alikes_controller",
        "dedupe_job",
        "duplicates",
        True,
        True,
        True,
        True,
    ),
    LongJob("cover_art", "artwork_lookup_controller", "job", "review", False, True, False, False),
    LongJob(
        "artwork_preflight",
        "artwork_apply_controller",
        "preflight_job",
        "review",
        False,
        False,
        False,
        False,
    ),
    LongJob(
        "artwork_mutation",
        "artwork_apply_controller",
        "mutation_job",
        "review",
        False,
        False,
        False,
        False,
    ),
    LongJob(
        "review_approval",
        "review_approvals_controller",
        "approval_job",
        "review",
        False,
        False,
        False,
        False,
    ),
    LongJob(
        "file_preflight",
        "review_apply_controller",
        "preflight_job",
        "review",
        False,
        True,
        False,
        False,
    ),
    LongJob(
        "file_mutation",
        "review_apply_controller",
        "mutation_job",
        "review",
        False,
        False,
        False,
        False,
    ),
    LongJob(
        "filename_preflight",
        "filename_rename_controller",
        "preflight_job",
        "review",
        False,
        False,
        False,
        False,
    ),
    LongJob(
        "filename_mutation",
        "filename_rename_controller",
        "mutation_job",
        "review",
        False,
        False,
        False,
        False,
    ),
    LongJob("maintenance", "maintenance_controller", "job", "settings", False, False, False, False),
    # 0.8.62: Clear all backups, its preview and its clear (a Pause kept on disk).
    LongJob("backup_clear", "backup_controls", "clear_job", "settings", True, True, True, False),
    # 0.8.62: the retention dry run (Review eligible backups…), a Pause kept on disk.
    LongJob(
        "backup_retention", "backup_controls", "retention_job", "settings", True, True, True, False
    ),
    LongJob("plex_sync", "plex_sync_controller", "sync_job", "library", False, True, True, False),
    LongJob(
        "plex_removal_rescan",
        "plex_sync_controller",
        "removal_rescan_job",
        "library",
        False,
        False,
        False,
        False,
    ),
    # 0.8.64: the check of every library folder for new playlists (a Pause keeps what it
    # checked; the folders are counted as it goes).
    LongJob(
        "playlist_check", "playlist_check_controller", "job", "library", True, True, True, False
    ),
)

# The keys in the activity strip's order (the order its line names running jobs).
STRIP_JOB_KEYS: Final[tuple[str, ...]] = tuple(job.key for job in LONG_JOBS)


def keys_for(place: JobPlace) -> tuple[str, ...]:
    """The keys of the jobs whose controls show in ``place``."""

    return tuple(job.key for job in LONG_JOBS if job.place == place)


LIBRARY_JOB_KEYS: Final = tuple(
    key
    for key in keys_for("library")
    # Research, processing and Full Auto have their own panels' Pause, Stop and Continue.
    if key not in {"identification", "library_processing", "full_auto", "full_auto_undo"}
)
REVIEW_JOB_KEYS: Final = tuple(
    key
    for key in keys_for("review")
    # Review's own progress line carries the approval and the Apply (its Stop included).
    if key not in {"review_approval", "file_preflight", "file_mutation"}
)
MAINTENANCE_JOB_KEYS: Final = keys_for("settings")


@dataclass(frozen=True, slots=True)
class ToolAudit:
    """A tool's audit outside the job base, with the same three controls (``AuditRun``)."""

    name: str
    # The window and its buttons' objectName prefix.
    where: str
    prefix: str
    # Continue after a Pause goes on from the next file; False: it reads the page again.
    partial_pages: bool


# 0.8.37 (part RD2, 6A stage 2): Credits, Comment frames, Duplicate copies and Plex artist items
# audit on the Tools page (their windows retired); the duplicate copies and Plex artist audits
# read a paused page again (their adapters, ``ui/tool_adapters_*.py``).
TOOL_AUDITS: Final[tuple[ToolAudit, ...]] = (
    ToolAudit("Tools page audits", "ui/tool_run.py", "toolRun", True),
)


# The tool windows' long jobs on the job base, which join the activity strip through
# ``MainWindow.register_tool_job``: (key, window).
TOOL_JOBS: Final[tuple[tuple[str, str], ...]] = (
    ("genre_repair", "ui/genres_page.py"),
    # 0.9.11: the three pages of the Sound workshop, also for Format conversion, Audio leveling and
    # Trim song starts and ends, which were pages of their own before.
    ("sound_workshop", "ui/sound_steps.py"),
    ("sound_leveling", "ui/sound_workshop.py"),
    ("audio_trim", "ui/audio_trim_page.py"),
    # 0.9.13: the search, the write and the Undo of the page.
    ("split_album", "ui/split_album_page.py"),
    ("tempo_key", "ui/tempo_key_workbench.py"),
    ("mood", "ui/mood_page.py"),
    # 0.8.23: the remaining windows.
    ("tool_workflow", "ui/tool_run.py"),
    # 0.8.62: the cover facts read, an operation run the main window follows.
    ("cover_facts_read", "ui/cover_facts_dialog.py"),
    # 0.8.63: Integrity check's run, an operation run the main window follows.
    ("integrity_recheck", "ui/integrity_recheck.py"),
    ("changed_files", "ui/changed_files_page.py"),
    ("changed_files_undo", "ui/changed_files_page.py"),
    ("reviewer_reconcile", "ui/reviewer_decisions.py"),
    ("duplicates_compare", "ui/duplicates_controller.py"),
    ("duplicates_write", "ui/duplicates_controller.py"),
    ("album_covers", "ui/mixed_covers_flow.py"),
    ("activity_undo", "ui/activity_wiring.py"),
    ("backup_preview", "ui/backup_controls.py"),
    # 0.8.62: two dialogs' writes, the window's jobs from the start (``ui/dialog_write_job``):
    # a paused one, kept on disk, shows while its dialog is closed and after a restart.
    ("unreadable_removal", "ui/unreadable_files_dialog.py"),
    ("duplicate_swaps", "ui/duplicate_swaps_dialog.py"),
    # 0.9.13: the comparison of a moved music folder, its takeover and Undo, as operation runs.
    ("moved_folder", "ui/moved_folder_dialog.py"),
)


__all__ = [
    "LIBRARY_JOB_KEYS",
    "LONG_JOBS",
    "MAINTENANCE_JOB_KEYS",
    "REVIEW_JOB_KEYS",
    "STRIP_JOB_KEYS",
    "TOOL_AUDITS",
    "TOOL_JOBS",
    "JobPlace",
    "LongJob",
    "ToolAudit",
    "keys_for",
]
