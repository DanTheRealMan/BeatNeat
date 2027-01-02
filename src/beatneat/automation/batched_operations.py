"""Tool-planned batches for large writes (0.7.82 part B).

Three operation pairs plan their own batches (``application/batch_planning.py``), so a caller
names any number of files (or removals) instead of packing 256-path windows itself:

* ``library.duplicates.remove.batches.preview`` / ``.execute`` (album-aware duplicates removal):
  the named files' look-alike clusters (database facts only) and the whole albums they touch
  (every track of each album unit, from the database: the ledger's split-expansion loop in one
  step) are components; components are packed under ``duplicates_batch_max_groups`` /
  ``duplicates_batch_max_files`` and never split, so a preview never refuses
  ``album_split_selection`` because of the batching. Each batch is previewed now (its own
  confirmation, bound into the plan's) and executed later through the unchanged
  ``library.duplicates.remove.execute`` path; every removal journals the plan's
  ``batch_run_id`` (``duplicate_batch_run_id``), which restores the whole planned run.
* ``library.full_auto.batches.preview`` / ``.execute``: the tracks of one album (its folder and
  album tag, or its album artist and album tag) and the copies of one recording (one stored
  fingerprint: one identity decision) are one component; batches of ``full_auto_batch_size``
  (default 128, the default tranche size; an album of up to 256 tracks gets a batch of its own,
  a larger one is refused, never split). Each batch's Full Auto preview binds its sources and
  settings; the execute runs ``library.full_auto.execute`` batch by batch with the run's
  per-track events.
* ``library.recovery.restore.preview`` / ``.execute``: every managed-recovery removal of
  duplicates runs, planned duplicates runs or Library Delete runs (``run_ids``), or any number of
  single removals (``operation_ids``; with ``recovery_restore_whole_albums`` the album's other
  removals of the same run too), restored in batches of whole folders
  (``recovery_restore_batch_size``) through the verified ``duplicates.restore`` path, the
  metadata carries undone when all their copies are back, then Plex re-synchronized in paced
  batches (``recovery_restore_plex_sync``; the Plex check's re-sync engine).

Each execute takes the preview's ``batches`` (paths and each batch's confirmation) back with the
plan's ``confirmation_id``: the plan digest proves they are the previewed plan, and each batch's
own execute re-plans and refuses on any change, so a batch that changed is skipped
(``batch_changed``) while the others run. Items refused with the same reason as last time
(``RefusalMemory``: a write refusal, a duplicate group's refusal, an occupied restore target)
are skipped as **standing refusals** while their state is unchanged
(``batch_skip_standing_refusals``, ``retry_refused`` takes them in again). A failed batch stops
the run by default. File policies use ``BatchFailures``. Cancel and pause stop between batches
(and between tracks inside a Full Auto batch).

0.7.88 (part A): the duplicates and Full Auto previews forecast recovery capacity
(``recovery_forecast``): each batch's recovery need (``recovery_need``: the removed copies and
carried kept copies, or one full-file backup per Full Auto track) judged in order against the
limits from one measurement of the recovery folder, with a headline (fits, or how many batches
would exceed, how much more is needed and the proposed limit). At execute, after a batch is
refused at the recovery limit (or a Full Auto batch stops tracks at it), a later batch is
attempted only when its need fits the room the refusal measured; the others are reported
``capacity_not_attempted`` (nothing written, the folder not walked again). Capacity refusals are
never remembered as standing refusals, so the next preview takes those files in again without
``retry_refused``.

0.8.0, duplicates batches:

* a remembered group refusal is checked with every member of the group, members the call did not
  name read from the Library database (``duplicates_standing_refusal_members`` = ``all_members``;
  0.7.99 checked it only when every member was named, so most standing ``different_albums`` groups
  of a chunk were previewed and refused again); the preview counts them in
  ``standing_refusal_summary`` (groups, files, by code, one line) without previewing them;
* standing refusals whose code is transient (``TRANSIENT_DUPLICATE_REFUSALS``) are expired when
  read (``duplicates_transient_refusals`` = ``expire_on_read``; ``expired_transient_refusals``):
  records from before 0.7.98, when ``playlists_unreadable`` could still stand, kept their groups
  out of every plan;
* when most named paths are no longer Library files the preview says ``report_stale`` first (the
  newest duplicates report's age, the share of paths gone, "run library.duplicates.audit again";
  ``duplicates_report_stale_percent``) instead of an empty plan without a headline;
* the execute's groups say what each carried to its kept copy (``user_data_carry``: ratings,
  plays, playlists, collections, labels, file frames, or "nothing to carry") and each batch names
  the user-data journal's run id (``user_data_journal_run_id``; ``duplicates_receipt_user_data``).
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from sqlalchemy import and_, or_, select, text

from beatneat.application import move_warnings, phase_timing
from beatneat.application import recovery_availability as availability
from beatneat.application.batch_planning import (
    CutLink,
    PlanItem,
    PlannedBatch,
    Refusal,
    RefusalMemory,
    SplitPolicy,
    plan_batches,
    plan_digest,
    resplit_batch,
    split_batch,
    state_identity,
)
from beatneat.application.duplicate_albums import AlbumIndex, album_track
from beatneat.application.duplicate_copies import AuditSettings, candidate_clusters, load_rows
from beatneat.application.home_overview import plural
from beatneat.application.interrupted_restores import RestoreUnfinishedError, plain_failure
from beatneat.application.moved_restores import removal_as_moved
from beatneat.application.mutation_plan import _playlists_from_document
from beatneat.application.plex_check import fold_name
from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
from beatneat.application.removal_playlist_undo import (
    PlaylistUndoWaits,
    PlaylistWait,
    RemovalPlaylistUndo,
)
from beatneat.application.removal_playlists import (
    PlaylistRemovalPreviewRequired,
)
from beatneat.application.restored_file import restore_notice
from beatneat.application.review_recording import FPCALC_MISSING, RECORDING_INCONCLUSIVE
from beatneat.application.unfinished_carries import said_unfinished, takes_back
from beatneat.application.video_tracks import VideoTrackIndex
from beatneat.application.volume_reachability import (
    volume_answers_cached,
    volume_root,
    volume_root_finder,
)
from beatneat.automation.batch_failures import THRESHOLD, BatchFailures, policy_settings, unsafe
from beatneat.automation.duplicate_receipts import (
    batch_group_receipt,
    latest_report,
    report_stale_document,
    standing_summary,
)
from beatneat.automation.plex_batch_memory import DEFERRED_PLEX_RECHECKS
from beatneat.automation.restore_undo import (
    carry_undo_id,
    restore_run_context,
    restore_undo_document,
)
from beatneat.automation.serialization import jsonable
from beatneat.db.duplicate_recovery_repository import payload_path
from beatneat.db.models import DuplicateRecoveryEventModel, InventoryRecordModel
from beatneat.db.moved_places import MovedPlaces
from beatneat.db.recording_notice import FullAutoRecordingNotice
from beatneat.db.repositories import RETIRED_PATH_KEY_MARKER, normalize_path
from beatneat.domain import duplicate_albums as albums
from beatneat.domain.not_in_library import says_not_in_library
from beatneat.domain.transient_errors import is_transient_message
from beatneat.platform_paths import managed_path

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

DUPLICATES: Final = "library.duplicates.remove"
FULL_AUTO: Final = "library.full_auto"
RESTORE: Final = "library.recovery.restore"
DUPLICATES_HARD_MAX_GROUPS: Final = 256
DUPLICATES_HARD_MAX_FILES: Final = 1_024
FULL_AUTO_HARD_MAX: Final = 256
_EXPANSION_ROUNDS: Final = 5
# 0.7.87: duplicates_batch_oversized and duplicates_batch_split_groups.
OVERSIZED_MODES: Final = ("split_by_album", "refuse")
SPLIT_GROUP_MODES: Final = ("refuse", "plan_parts")
# The groups spanning batches a preview lists (all are counted in oversized_summary).
MAX_LISTED_CUT_GROUPS: Final = 500
# 0.8.61: the left-out files with a video track a plan lists (it counts all of them).
MAX_LISTED_VIDEO_FILES: Final = 200
_GENERIC_OWNERS: Final = frozenset(
    {"variousartists", "variousartist", "various", "va", "unknownartist", ""}
)
_CHUNK: Final = 500
# Duplicate refusals that follow from another group's refusal or from the selection (never
# remembered: they change when the other group or the selection changes).
DERIVED_DUPLICATE_REFUSALS: Final = frozenset(
    {"album_split_selection", "album_removal_blocked", "not_selected", "group_changed"}
)
# 0.7.98 part B: refusals an outage explains (Plex did not answer the playlist
# read): never remembered as standing refusals, so the groups are planned again once Plex
# answers (otherwise every group of a preview is refused while Plex answers 503).
# The 0.7.98 merge adds part A's user_data_unreadable (Plex did not answer the read of a removed
# copy's or a retained copy's user data): it pauses a batch preview under duplicates_plex_outage
# like playlists_unreadable and is never remembered either.
TRANSIENT_DUPLICATE_REFUSALS: Final = frozenset({"playlists_unreadable", "user_data_unreadable"})
# The stop reason of a duplicates run paused by a Plex outage (the runs server resumes it when
# Plex answers, like a tranche job's: operation_runs_resume_after_outage).
DUPLICATES_PLEX_UNREACHABLE: Final = "plex_unreachable"
# Full Auto outcomes that refuse a track until the file or its inventory changes.
FULL_AUTO_REFUSALS: Final = frozenset({"write_refused", "source_recovery_required"})
# 0.7.93: the integrity findings an unreadable moment leaves behind; a
# refusal that rests only on them is no standing refusal.
_READ_FAILURE_CODES: Final = frozenset({"unavailable", "read_failed", "unreachable"})
BATCH_STATUS_MESSAGES: Final[Mapping[str, str]] = {
    "completed": "The batch ran.",
    "batch_changed": (
        "The batch's files, groups or settings changed since the plan's preview; it was skipped "
        "(nothing written). Preview again for these files."
    ),
    "batch_refused": "The batch's execute refused; nothing of it was written.",
    "failed": "The batch failed; see message.",
    "not_run": "The run stopped before this batch.",
    # 0.7.88 (part A).
    "capacity_not_attempted": (
        "Not attempted: an earlier batch reached the recovery limit and this batch's recovery "
        "need does not fit the room left (nothing written; the recovery folder was not walked "
        "again). Raise the limit or free space, then preview again: capacity refusals are never "
        "standing refusals."
    ),
}
_SIZE_MODES: Final = frozenset({"disk_space", "both"})
_COUNT_MODES: Final = frozenset({"file_count", "both"})


def _absolute(path: Path | str) -> Path:
    return Path(path).expanduser().absolute()


def _album_unit(unit: str) -> bool:
    """0.7.87: a whole album's unit is never split (a duplicate group's may span batches)."""

    return unit.startswith("album:")


def _pattern_preview_detail(preview: Mapping[str, Any]) -> dict[str, Any]:
    fields = (
        "removal_destinations",
        "companions",
        "companion_refusal",
        "carries",
        "user_data_carries",
        "carries_held_compilation",
        "playlists",
    )
    return {
        **{field: preview.get(field) for field in fields},
        "groups": [
            {
                "group_id": group["group_id"],
                "kept_paths": group["kept_paths"],
                "remove_paths": group["remove_paths"],
                "playlists": group["playlists"],
                "playlist_targets": group["playlist_targets"],
            }
            for group in preview.get("groups", ())
        ],
        # Their files stay where they are: the window's question accounts for every named file.
        "refused": [
            {
                "refused": group["refused"],
                "paths": [member["path"] for member in group.get("members", ())],
            }
            for group in preview.get("refused", ())
        ],
    }


def _batch_keeps(paths: Sequence[str], protected: set[str]) -> list[Path]:
    if not protected:
        return []
    return [Path(path) for path in paths if normalize_path(_absolute(path)) in protected]


def _bulk_keeps(named: Sequence[Path]) -> dict[str, Any]:
    return {"kept_paths": named, "omit_kept_groups": True} if named else {}


def _bound_duplicates_batch(item: Mapping[str, Any]) -> BoundBatch:
    return BoundBatch(
        tuple(item["paths"]),
        str(item["confirmation_id"]),
        held_paths=tuple(item.get("held_paths") or ()),
        split_component=item.get("split_component"),
        plan_oversized=item.get("plan_oversized"),
    )


def _recovery_need(value: object) -> tuple[int, int] | None:
    """0.7.88 (part A): a batch's ``recovery_need`` ``{"files": n, "bytes": b}`` (None when
    absent or malformed; informational, never bound into a confirmation)."""

    if not isinstance(value, Mapping):
        return None
    files, size = value.get("files"), value.get("bytes")
    if any(
        isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in (files, size)
    ):
        return None
    return int(cast(int, files)), int(cast(int, size))


def _need_document(need: tuple[int, int]) -> dict[str, int]:
    return {"files": need[0], "bytes": need[1]}


@dataclass(slots=True)
class _CapacityRoom:
    """0.7.88 (part A): what is left under the recovery limit after a capacity refusal.

    ``files``/``size`` None: that limit is not enforced. A later batch is attempted only when its
    need fits; each attempted batch still checks the folder itself before it changes anything.
    """

    refused_batch: int
    message: str
    assessment: dict[str, Any]
    files: int | None
    size: int | None
    not_attempted: int = 0

    @classmethod
    def from_assessment(
        cls, position: int, message: str, assessment: Mapping[str, Any], mode: str
    ) -> _CapacityRoom:
        def room(limit_key: str, current_key: str, modes: frozenset[str]) -> int | None:
            if mode not in modes:
                return None
            limit, current = assessment.get(limit_key), assessment.get(current_key)
            if not isinstance(limit, int) or not isinstance(current, int):
                return 0
            return max(0, limit - current)

        return cls(
            refused_batch=position,
            message=message,
            assessment=dict(assessment),
            files=room("maximum_file_count", "current_file_count", _COUNT_MODES),
            size=room("maximum_bytes", "current_bytes", _SIZE_MODES),
        )

    def fits(self, need: tuple[int, int] | None) -> bool:
        if need is None:
            return False
        return (self.files is None or need[0] <= self.files) and (
            self.size is None or need[1] <= self.size
        )

    def take(self, need: tuple[int, int] | None) -> None:
        if need is None:
            return
        if self.files is not None:
            self.files = max(0, self.files - need[0])
        if self.size is not None:
            self.size = max(0, self.size - need[1])

    def document(self) -> dict[str, Any]:
        return {
            "refused_batch": self.refused_batch,
            "message": self.message,
            "assessment": self.assessment,
            "room_files": self.files,
            "room_bytes": self.size,
            "batches_not_attempted": self.not_attempted,
            "next_step": (
                "Raise the recovery limit, let it follow the proposal based on available "
                "space, or free space in recovery. Preview the same files again to "
                "include batches that were refused or never started."
            ),
        }


def _attach_forecast(batches: list[dict[str, Any]], forecast: Mapping[str, Any] | None) -> None:
    """0.7.88 (part A): each batch's forecast status beside its recovery need."""

    if not forecast:
        return
    by_index = {
        int(item["index"]): item
        for item in cast(list[dict[str, Any]], forecast.get("batches") or [])
        if isinstance(item, Mapping) and isinstance(item.get("index"), int)
    }
    position = 0
    for batch in batches:
        if batch.get("recovery_need") is None:
            continue
        item = by_index.get(position)
        position += 1
        if item is not None:
            batch["recovery_forecast"] = item.get("status")


def oversized_summary(
    plan: Any,
    oversized: Sequence[Mapping[str, Any]],
    cut_links: Sequence[CutLink],
    split_settings: Mapping[str, str],
    *,
    max_files: int,
    max_groups: int,
    items_by_key: Mapping[str, PlanItem] | None = None,
) -> dict[str, Any]:
    """0.7.87: the counts of what did not fit one batch, and sentences for the summary.

    ``items_by_key`` (the plan's items) lets it count the whole albums of the split components
    and those holding a held file (never removed whole in the run).

    Example: one component of over 50,000 files and 8,000 duplicate groups was set aside in
    ``oversized`` without a word in the summary, while the run removed the rest.
    """

    def total(code: str, key: str) -> int:
        return sum(int(entry.get(key) or 0) for entry in oversized if entry.get("code") == code)

    held_keys = {item for link in cut_links if link.held for item in link.items}
    held_files = len(held_keys)
    refused_links = sum(1 for link in cut_links if link.held)
    split_albums: set[str] = set()
    held_albums: set[str] = set()
    if items_by_key is not None:
        for batch in plan.batches:
            if batch.split_component is None:
                continue
            for key in batch.items:
                item = items_by_key.get(key)
                if item is None:
                    continue
                for unit in item.units:
                    if _album_unit(unit):
                        split_albums.add(unit)
                        if key in held_keys:
                            held_albums.add(unit)
    counts: dict[str, Any] = {
        "oversized_components": split_settings["duplicates_batch_oversized"],
        "split_groups": split_settings["duplicates_batch_split_groups"],
        "batch_limits": {"files": max_files, "groups": max_groups},
        "components_split": len(plan.split),
        "files_in_split_components": sum(component.item_count for component in plan.split),
        "groups_in_split_components": sum(component.groups for component in plan.split),
        "batches_from_split_components": sum(len(component.batches) for component in plan.split),
        "groups_spanning_batches": len(cut_links),
        "groups_refused_spanning_batches": refused_links,
        "groups_planned_in_parts": len(cut_links) - refused_links,
        "held_files": held_files,
        "albums_in_split_components": len(split_albums),
        "albums_holding_held_files": len(held_albums),
        "components_not_planned": sum(
            1 for entry in oversized if entry.get("code") == "component_too_large"
        ),
        "files_not_planned": total("component_too_large", "item_count")
        + total("album_too_large", "item_count"),
        "groups_not_planned": total("component_too_large", "groups")
        + total("album_too_large", "groups"),
        "albums_too_large": sum(1 for entry in oversized if entry.get("code") == "album_too_large"),
        "batch_previews_refused": sum(
            1 for entry in oversized if entry.get("code") == "batch_preview_refused"
        ),
    }
    attention: list[str] = []
    for component in plan.split[:5]:
        attention.append(
            f"A component of {component.item_count:,} files and {component.groups:,} duplicate "
            f"groups is larger than one batch ({max_files:,} files, {max_groups:,} groups); it "
            f"was split along whole albums into {len(component.batches):,} batches (no album "
            "is split)."
        )
    if len(plan.split) > 5:
        attention.append(f"... and {len(plan.split) - 5:,} more split components.")
    if refused_links:
        albums_note = (
            f" {len(held_albums):,} of the {len(split_albums):,} whole albums of the split "
            "components hold such a file and are not removed whole in this run."
            if split_albums
            else ""
        )
        attention.append(
            (
                f"{refused_links:,} duplicate groups span two or more batches and were refused. "
                f"Your Duplicates: groups across batches setting holds their {held_files:,} files "
                f"and keeps the albums whole. You can let each batch decide the copies it "
                f"holds instead."
            )
            + albums_note
        )
    if len(cut_links) - refused_links:
        attention.append(
            f"{len(cut_links) - refused_links:,} duplicate groups span two or more "
            f"batches and are planned in parts. Your Duplicates: groups across batches setting "
            f"lets each batch "
            f"decide the copies it holds. A copy can be removed only for one kept in the "
            f"same batch."
        )
    if counts["components_not_planned"]:
        attention.append(
            f"Your Duplicates: larger than a batch setting leaves out "
            f"{counts['components_not_planned']:,} components with "
            f"{total('component_too_large', 'item_count'):,} files and "
            f"{total('component_too_large', 'groups'):,} duplicate groups that exceed one "
            f"batch."
        )
    if counts["albums_too_large"]:
        attention.append(
            f"{counts['albums_too_large']:,} albums with "
            f"{total('album_too_large', 'item_count'):,} files could not be planned "
            f"because a single album exceeds one batch."
        )
    if counts["batch_previews_refused"]:
        attention.append(
            f"{counts['batch_previews_refused']:,} batches were refused by their previews. "
            f"See the list of oversized batches."
        )
    counts["attention_needed"] = bool(attention)
    return {"counts": counts, "attention": attention}


def _cancelled(is_cancelled: Callable[[], bool] | None) -> bool:
    return is_cancelled is not None and is_cancelled()


def _hex32(value: object, name: str) -> str:
    text_value = str(value).strip().lower()
    if len(text_value) != 32 or any(
        character not in "0123456789abcdef" for character in text_value
    ):
        raise ValueError(f"{name} holds 32-hex identifiers.")
    return text_value


def _sorted_paths(values: Sequence[str]) -> list[str]:
    return sorted(dict.fromkeys(values), key=lambda value: (value.casefold(), value))


@dataclass(frozen=True, slots=True)
class BoundBatch:
    """One batch of a plan as the execute receives it back.

    0.7.87: a batch of a split component also carries its ``held_paths`` (named so their
    albums stay whole, never grouped), its ``split_component`` and, on the plan's first batch,
    the plan's ``plan_oversized`` summary (reported by the run); each is bound into the plan's
    confirmation only when present, so every other plan's confirmation is unchanged.
    """

    paths: tuple[str, ...]
    confirmation_id: str
    held_paths: tuple[str, ...] = ()
    split_component: int | None = None
    plan_oversized: Mapping[str, Any] | None = None
    # 0.7.88 (part A): the preview's recovery need (informational; never bound: a batch that is
    # attempted checks the recovery folder itself).
    recovery_need: tuple[int, int] | None = field(default=None, compare=False)

    def authority(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "paths": _sorted_paths(self.paths),
            "confirmation_id": self.confirmation_id,
        }
        if self.held_paths:
            document["held_paths"] = _sorted_paths(self.held_paths)
        if self.split_component is not None:
            document["split_component"] = self.split_component
        if self.plan_oversized:
            document["plan_oversized"] = dict(self.plan_oversized)
        return document


def bound_batches(value: object) -> list[BoundBatch]:
    """``batches`` of an execute: a list of ``{"paths": [...], "confirmation_id": "..."}``
    (0.7.87: with ``held_paths``, ``split_component`` and ``plan_oversized`` as returned)."""

    if not isinstance(value, list) or not value:
        raise ValueError("Include all the batches from the preview.")
    found: list[BoundBatch] = []
    for entry in value:
        if not isinstance(entry, Mapping):
            raise ValueError("Each batch is an object with paths and confirmation_id.")
        paths = entry.get("paths")
        confirmation = entry.get("confirmation_id")
        if (
            not isinstance(paths, list)
            or not paths
            or not all(isinstance(path, str) and path.strip() for path in paths)
        ):
            raise ValueError("Each batch names its paths.")
        if not isinstance(confirmation, str) or not 1 <= len(confirmation) <= 128:
            raise ValueError("Each batch carries its confirmation_id from the preview.")
        held = entry.get("held_paths") or []
        if not isinstance(held, list) or not all(
            isinstance(path, str) and path.strip() for path in held
        ):
            raise ValueError("A batch's held_paths is the preview's list of paths.")
        split_component = entry.get("split_component")
        if split_component is not None and (
            isinstance(split_component, bool) or not isinstance(split_component, int)
        ):
            raise ValueError("A batch's split_component is the preview's number.")
        plan_oversized = entry.get("plan_oversized")
        if plan_oversized is not None and not isinstance(plan_oversized, Mapping):
            raise ValueError("A batch's plan_oversized is the preview's summary object.")
        absolute = tuple(str(_absolute(path)) for path in paths)
        held_absolute = tuple(str(_absolute(path)) for path in held)
        if not {normalize_path(Path(path)) for path in held_absolute} <= {
            normalize_path(Path(path)) for path in absolute
        }:
            raise ValueError("A batch's held_paths are paths of the batch.")
        found.append(
            BoundBatch(
                absolute,
                confirmation,
                held_paths=held_absolute,
                split_component=split_component,
                plan_oversized=plan_oversized,
                recovery_need=_recovery_need(entry.get("recovery_need")),
            )
        )
    return found


@dataclass(slots=True)
class _Outcomes:
    batches: list[dict[str, Any]] = field(default_factory=list)
    stop_reason: str | None = None

    def add(self, document: dict[str, Any]) -> None:
        document.setdefault("message", BATCH_STATUS_MESSAGES.get(str(document.get("status")), ""))
        self.batches.append(document)

    def status(self) -> str:
        statuses = [str(item.get("status")) for item in self.batches]
        ran = [status for status in statuses if status == "completed"]
        if self.stop_reason == "cancelled":
            return "cancelled"
        if (
            ran
            and len(ran) + statuses.count("previously_checked") == len(statuses)
            and self.stop_reason is None
        ):
            return "completed"
        return "partial" if ran else "failed"


def _remaining_full_auto(
    batch: BoundBatch, saved: Mapping[str, Any]
) -> tuple[BoundBatch, list[str]]:
    """Narrow a verified confirmation, never approve a newly calculated preview.

    Recheck the bytes even if a size/mtime memo exists. Keep every shared condition
    (including album moves) intact. A different plan fails the usual execute check.
    """
    from beatneat.application.metadata_mutation import (
        MetadataMutationError,
        capture_source_identity,
    )
    from beatneat.automation.service import _confirmation_digest
    from beatneat.ui.messages_write_safety import FILE_AGAIN

    original = saved.get("preview")
    if not isinstance(original, Mapping) or _confirmation_digest(original) != batch.confirmation_id:
        raise ValueError(FILE_AGAIN())
    wanted = set(saved["paths"])
    if not wanted or not wanted <= set(batch.paths) or "sources" not in original:
        raise ValueError(FILE_AGAIN())
    sources = []
    changed: list[str] = []
    for source in original["sources"]:
        name = source["path"]
        if name not in wanted:
            continue
        try:
            current = capture_source_identity(Path(name))
        except (OSError, MetadataMutationError):
            current = None
        if current is None or (
            current.size_bytes != source["size_bytes"]
            or current.modified_time_ns != source["modified_time_ns"]
            or current.sha256_hex != source["sha256"]
        ):
            changed.append(name)
        else:
            sources.append(source)
    paths = tuple(row["path"] for row in sources)
    if len(paths) + len(changed) != len(wanted):
        raise ValueError(FILE_AGAIN())
    scope = {**original, "paths": list(paths), "sources": sources}
    for key in (
        "automatic_covers",
        "keep_album_paths",
        "album_review_holds",
        "pending_album_folders",
    ):
        if key in original:
            scope[key] = {p: value for p, value in original[key].items() if p in paths}
            if not scope[key] and key != "automatic_covers":
                del scope[key]
    for key in (
        "artwork_choices",
        "playlist_review_holds",
        "media_server_review_holds",
        "cue_sheet_holds",
        "companion_moves",
        "folder_rests",
        "folder_image_holds",
    ):
        if key in original:
            scope[key] = [row for row in original[key] if row["path"] in paths]
            if not scope[key]:
                del scope[key]
    if "artwork_choices" in original and "artwork_choices" not in scope:
        settings = dict(original["settings"])
        for name in (
            "full_auto_reviewed_cover_on_held_tracks",
            "full_auto_reviewed_cover_retry",
            "full_auto_cover_only_without_candidate",
        ):
            settings.pop(name, None)
        scope["settings"] = settings
    return replace(batch, paths=paths, confirmation_id=_confirmation_digest(scope)), changed


def _continued_duplicate_batches(
    bound: Sequence[BoundBatch], previous: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    if previous is None:
        return []
    batches = previous.get("batches")
    if not isinstance(batches, list) or len(batches) != len(bound):
        raise ValueError("The previous removal checkpoint does not match the confirmed plan.")
    completed = []
    pending = False
    for index, batch in enumerate(batches):
        if (
            not isinstance(batch, Mapping)
            or batch.get("index") != index
            or batch.get("path_count") != len(bound[index].paths)
        ):
            raise ValueError("The previous removal checkpoint does not match the confirmed plan.")
        if batch.get("status") == "not_run":
            pending = True
        elif pending or batch.get("status") not in BATCH_STATUS_MESSAGES:
            raise ValueError("The previous removal checkpoint does not match the confirmed plan.")
        else:
            completed.append(dict(batch))
    return completed


def _fail_codes(raw: object) -> set[str]:
    """The fail-severity codes of a stored integrity-findings document."""

    try:
        findings = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return set()
    if not isinstance(findings, list):
        return set()
    return {
        str(finding.get("code"))
        for finding in findings
        if isinstance(finding, dict) and finding.get("severity") == "fail"
    }


class BatchedOperations:
    """Planned batches of the duplicates removal, Full Auto and the managed-recovery restore."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self.memory = RefusalMemory(service.session_factory)

    def _settings(self) -> Any:
        return self._service._settings()

    def _memory_days(self) -> int:
        return int(self._settings().batch_refusal_memory_days)

    def _transient_refusal(
        self, item: Mapping[str, Any], root_of: Callable[[Path], Path] = volume_root
    ) -> bool:
        """0.7.93 (sources refused during a NAS outage came back as
        standing refusals although they were readable and unchanged): whether a refusal was
        storage's doing and must not be remembered. A transient network error or a recovery
        location that could not be inspected in its message, a volume that does not answer now,
        or a source whose only failure is an earlier unreadable moment (a scan's network error,
        an integrity audit that could not read the file)."""

        # A tool can return, or a comparison can finish, without the song's
        # identity changing. Standing refusal memory must not skip the retry.
        refusal = item.get("write_refusal")
        if isinstance(refusal, Mapping) and refusal.get("cause") in (
            FPCALC_MISSING,
            RECORDING_INCONCLUSIVE,
        ):
            return True
        classification = item.get("recovery_classification")
        detail = classification.get("detail") if isinstance(classification, Mapping) else None
        words = " ".join(
            str(value)
            for value in (item.get("message"), item.get("reason"), item.get("error"), detail)
            if value
        )
        if is_transient_message(words) or "could not be inspected" in words:
            return True
        raw = str(item.get("path") or "")
        if not raw:
            return False
        path = Path(raw)
        if not volume_answers_cached(root_of(path)):
            return True
        if str(item.get("outcome") or "") != "source_recovery_required":
            return False
        with self._service.session_factory() as session:
            row = session.execute(
                text(
                    "SELECT status, error_message, audio_integrity_state, audio_integrity_findings "
                    "FROM inventory_records WHERE normalized_path = :key"
                ),
                {"key": normalize_path(path)},
            ).first()
        if row is None:
            return False
        if row[0] == "error" and is_transient_message(row[1]):
            return True
        return (
            row[2] == "fail" and bool(codes := _fail_codes(row[3])) and codes <= _READ_FAILURE_CODES
        )

    def _skip_standing(self, retry_refused: bool) -> bool:
        return bool(self._settings().batch_skip_standing_refusals) and not retry_refused

    # -- the duplicates removal ----------------------------------------------------------------

    def _duplicate_settings(self) -> dict[str, Any]:
        settings = self._settings()
        return {
            "duplicates_batch_max_groups": settings.duplicates_batch_max_groups,
            "duplicates_batch_max_files": settings.duplicates_batch_max_files,
            **policy_settings(settings),
        }

    def _split_settings(
        self, oversized_components: str | None, split_groups: str | None
    ) -> dict[str, str]:
        """0.7.87: what the plan does with a component beyond one batch, and with a group whose
        albums land in different batches (the settings, or this call's overrides)."""

        settings = self._settings()
        mode = oversized_components or settings.duplicates_batch_oversized
        cut = split_groups or settings.duplicates_batch_split_groups
        if mode not in OVERSIZED_MODES:
            raise ValueError(f"oversized_components is one of {', '.join(OVERSIZED_MODES)}.")
        if cut not in SPLIT_GROUP_MODES:
            raise ValueError(f"split_groups is one of {', '.join(SPLIT_GROUP_MODES)}.")
        return {"duplicates_batch_oversized": mode, "duplicates_batch_split_groups": cut}

    def preview_duplicates(
        self,
        paths: Sequence[Path],
        *,
        synchronize_plex: bool = True,
        kept_paths: Sequence[Path] = (),
        retry_refused: bool = False,
        oversized_components: str | None = None,
        split_groups: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        allowed_group_ids: frozenset[str] | None = None,
        pattern: str | None = None,
    ) -> dict[str, Any]:
        """Plan and preview the album-aware removal of any number of files (read-only).

        0.7.87: a component beyond one batch is split along its whole albums
        (``duplicates_batch_oversized``, ``oversized_components`` for one plan); a group whose
        albums land in different batches is refused with its files held, or planned in parts
        (``duplicates_batch_split_groups``, ``split_groups``). ``oversized_summary`` and
        ``attention`` report both with their counts.
        """

        from beatneat.automation.duplicate_copy_operations import (
            DuplicateGroupLimitExceeded,
            _kept_keys,
        )
        from beatneat.ui.messages_duplicates import DUP_KEEP_FILES

        if len(paths) < 2:
            raise ValueError("Choose at least two files.")
        split_settings = self._split_settings(oversized_components, split_groups)
        started = time.monotonic()
        user_settings = self._settings()
        synchronize_plex = synchronize_plex and user_settings.plex_sync_mode != "prepare"
        # 0.7.98 part B: Plex unavailable: say so first and pause the run (it is
        # resumed when Plex answers) instead of refusing every group playlists_unreadable.
        if user_settings.plex_enabled and user_settings.duplicates_plex_outage == (
            "pause_and_resume"
        ):
            outage = self._plex_unavailable(checked="before planning")
            if outage is not None:
                return self._paused_for_plex(outage, named=len(paths))
        audit_settings = AuditSettings.from_user_settings(user_settings)
        factory = self._service.session_factory
        requested = {normalize_path(_absolute(path)): _absolute(path) for path in paths}
        protected = _kept_keys(kept_paths, set(requested)) if kept_paths else set()
        pending_keeps = protected.copy()
        left_out_groups: list[dict[str, Any]] = []
        remove_paths: list[str] = []
        # 0.8.61: the named files with a video track are left out of every batch (Files with a
        # video track in Duplicates = Leave out); each batch's plan checks its files again.
        # 0.8.62 (T0994): a file whose tracks cannot be read is left out too (``unknown``).
        videos = VideoTrackIndex.for_settings(
            factory, user_settings, remember=False, require_verdict=True
        )
        rows = load_rows(factory, paths=list(requested.values()), videos=videos)
        left_out_video = [entry.document() for entry in videos.left_out()]
        found = {normalize_path(Path(row.path)) for row in rows} | {
            normalize_path(Path(str(entry["path"]))) for entry in left_out_video
        }
        not_current = [str(path) for key, path in requested.items() if key not in found]
        # 0.8.0: most named paths gone: the report they came from is stale.
        stale = report_stale_document(
            named=len(requested),
            not_current=len(not_current),
            percent=int(user_settings.duplicates_report_stale_percent),
            report=latest_report(self._service.paths.data_dir / "reports"),
        )
        # Standing refusals: a group refused last time whose files are unchanged.
        expired: list[dict[str, Any]] = []
        standing = self._standing_duplicate_refusals(rows, retry_refused, expired=expired)
        excluded = {key for refusal in standing for key in refusal["path_keys"]}
        rows = [row for row in rows if normalize_path(Path(row.path)) not in excluded]
        # Expand with every track of each whole album the files touch (never split an album).
        added = 0
        index: AlbumIndex | None = None
        if audit_settings.keep_whole_albums:
            for _round in range(_EXPANSION_ROUNDS):
                index = AlbumIndex.for_rows(
                    factory, rows, min_tracks=audit_settings.whole_album_min_tracks, videos=videos
                )
                known = {albums.path_key(row.path) for row in rows}
                extra = [
                    unit_row
                    for unit in index.units
                    for unit_row in index.rows_of(unit)
                    if albums.path_key(unit_row.path) not in known
                    and normalize_path(Path(unit_row.path)) not in excluded
                ]
                if not extra:
                    break
                unique_extra = {albums.path_key(row.path): row for row in extra}
                rows = [*rows, *unique_extra.values()]
                added += len(unique_extra)
        clusters = candidate_clusters(rows, tolerance=audit_settings.tolerance)
        clustered = {albums.path_key(row.path) for cluster in clusters for row in cluster}
        unit_of: dict[str, str] = {}
        if index is not None:
            for unit_id, unit in index.units.items():
                for member in unit.paths:
                    unit_of[albums.path_key(member)] = unit_id
        touched_units = {unit_of[key] for key in clustered if key in unit_of}
        items: list[PlanItem] = []
        affinity: dict[str, str] = {}
        cluster_of: dict[str, int] = {}
        for position, cluster in enumerate(clusters):
            for row in cluster:
                cluster_of[albums.path_key(row.path)] = position
        first_of_cluster: set[int] = set()
        not_grouped = 0
        for row in rows:
            key = albums.path_key(row.path)
            unit_key = unit_of.get(key)
            cluster_index = cluster_of.get(key)
            if cluster_index is None and unit_key not in touched_units:
                not_grouped += 1
                continue
            units = tuple(
                value
                for value in (
                    None if cluster_index is None else f"cluster:{cluster_index}",
                    None if unit_key is None else f"album:{unit_key}",
                )
                if value is not None
            )
            groups = 0
            if cluster_index is not None and cluster_index not in first_of_cluster:
                first_of_cluster.add(cluster_index)
                groups = 1
            items.append(PlanItem(key=row.path, units=units, weight=1, groups=groups))
            # 0.7.87: the album (and album artist) a copy belongs to: one album's copies in
            # other folders, and its loose copies, are kept together when a component splits.
            folded = albums.album_unit_key(album_track(row))
            if folded is not None:
                affinity[row.path] = "|".join(folded)
        settings = self._duplicate_settings()
        policy = (
            SplitPolicy(
                atomic=_album_unit,
                affinity=affinity,
                cut=(
                    "hold"
                    if split_settings["duplicates_batch_split_groups"] == "refuse"
                    else "parts"
                ),
            )
            if split_settings["duplicates_batch_oversized"] == "split_by_album"
            else None
        )
        max_files = int(settings["duplicates_batch_max_files"])
        max_groups = int(settings["duplicates_batch_max_groups"])
        plan = plan_batches(
            items,
            max_weight=max_files,
            hard_max_weight=DUPLICATES_HARD_MAX_FILES,
            max_groups=max_groups,
            hard_max_groups=DUPLICATES_HARD_MAX_GROUPS,
            split=policy,
        )
        items_by_key = {item.key: item for item in items}
        batches: list[dict[str, Any]] = []
        pattern_details: list[dict[str, Any]] = []
        refused_total: dict[str, int] = {}
        nothing = 0
        oversized = [component.document() for component in plan.oversized]
        cut_links: list[CutLink] = list(plan.cut)
        queue: list[PlannedBatch] = list(plan.batches)
        done = 0
        total = len(items)
        refusals: list[Refusal] = []
        rows_by_key = {normalize_path(Path(row.path)): row for row in rows}
        while queue:
            if _cancelled(is_cancelled):
                return {"cancelled": True, "read_only": True}
            batch = queue.pop(0)
            named = _batch_keeps(batch.items, protected)
            if named and batch.split_component is not None:
                # A partial group cannot establish which of its other files must stay.
                raise ValueError(DUP_KEEP_FILES.text)
            try:
                preview = self._service._duplicate_copies().preview(
                    paths=[Path(path) for path in batch.items],
                    synchronize_plex=synchronize_plex,
                    held_paths=[Path(path) for path in batch.held],
                    # 0.7.88 (part A): forecast once below instead of walking per batch.
                    recovery_capacity=False,
                    **_bulk_keeps(named),
                    allow_playlist_files=False,
                )
            except ValueError as exc:
                halves: Sequence[PlannedBatch] | None = None
                if isinstance(exc, DuplicateGroupLimitExceeded):
                    if batch.split_component is None or policy is None:
                        halves = split_batch(batch)
                    else:
                        # 0.7.87: a split component's batch splits again along its albums.
                        resplit = resplit_batch(
                            batch,
                            items_by_key,
                            policy,
                            max_weight=max_files,
                            hard_max_weight=DUPLICATES_HARD_MAX_FILES,
                            max_groups=max(1, min(max_groups, batch.groups) // 2),
                        )
                        if resplit is not None:
                            halves, more_cut = resplit
                            cut_links.extend(more_cut)
                if halves is not None:
                    queue[:0] = list(halves)
                    continue
                if named:
                    raise
                oversized.append(
                    {
                        "code": (
                            "local_playlist_preview_required"
                            if isinstance(exc, PlaylistRemovalPreviewRequired)
                            else "batch_preview_refused"
                        ),
                        "message": str(exc),
                        "item_count": len(batch.items),
                        "items": list(batch.items[:20]),
                    }
                )
                continue
            done += len(batch.items)
            if protected:
                pending_keeps.difference_update(normalize_path(path) for path in named)
                left_out_groups.extend(preview.get("left_out_groups", ()))
                remove_paths.extend(
                    path for group in preview["groups"] for path in group["remove_paths"]
                )
            if progress is not None:
                progress(done, total, f"Previewed {plural(len(batches) + 1, 'batch', 'batches')}")
            if allowed_group_ids is not None and any(
                str(group.get("group_id")) not in allowed_group_ids
                or group.get("pattern") != pattern
                for group in cast(list[dict[str, Any]], preview.get("groups") or [])
            ):
                raise ValueError(
                    "The files now form a group outside this pattern's selection. Compare again."
                )
            batch_transient = False
            for group in cast(list[dict[str, Any]], preview.get("refused") or []):
                codes = [
                    str(item.get("code"))
                    for item in cast(list[dict[str, Any]], group.get("refused") or [])
                ] or [str(code) for code in group.get("not_removable") or []]
                for code in codes:
                    refused_total[code] = refused_total.get(code, 0) + 1
                batch_transient = batch_transient or bool(set(codes) & TRANSIENT_DUPLICATE_REFUSALS)
                # 0.7.98 part B: an outage's refusal is never a standing one.
                intrinsic = [
                    code
                    for code in codes
                    if code not in DERIVED_DUPLICATE_REFUSALS
                    and code not in TRANSIENT_DUPLICATE_REFUSALS
                ]
                if intrinsic:
                    refusals.extend(self._duplicate_refusal(group, intrinsic[0], rows_by_key))
            if (
                batch_transient
                and user_settings.duplicates_plex_outage == "pause_and_resume"
                and (outage := self._plex_unavailable(checked="while planning")) is not None
            ):
                # Plex stopped answering during the plan: pause; nothing is remembered.
                return self._paused_for_plex(outage, named=len(requested))
            if not preview.get("confirmation_id"):
                nothing += 1
                continue
            document: dict[str, Any] = {
                "index": len(batches),
                "paths": list(batch.items),
                "path_count": len(batch.items),
                "confirmation_id": preview["confirmation_id"],
                "group_count": preview.get("group_count"),
                "files_removed": preview.get("files_removed"),
                "proposals_removed": preview.get("proposals_removed", 0),
                "bytes_freed": preview.get("bytes_freed"),
                "carry_count": preview.get("carry_count"),
                "refused_count": preview.get("refused_count"),
                "refused_by_reason": preview.get("refused_by_reason"),
                # 0.7.88 (part A): what the batch puts in the recovery folder.
                "recovery_need": preview.get("recovery_need"),
            }
            if companions := preview.get("companions"):
                document["companions"] = companions
            if companion_refusal := preview.get("companion_refusal"):
                document["companion_refusal"] = companion_refusal
            if batch.split_component is not None:
                # 0.7.87: a batch of a split component (bound into the plan's confirmation).
                document["split_component"] = batch.split_component
                if batch.held:
                    document["held_paths"] = list(batch.held)
                    document["held_count"] = len(batch.held)
            batches.append(document)
            if allowed_group_ids is not None:
                pattern_details.append(_pattern_preview_detail(preview))
        if pending_keeps:
            raise ValueError(DUP_KEEP_FILES.text)
        if refusals:
            self.memory.record(DUPLICATES, refusals, max_age_days=self._memory_days())
        summary = oversized_summary(
            plan,
            oversized,
            cut_links,
            split_settings,
            max_files=max_files,
            max_groups=max_groups,
            items_by_key=items_by_key,
        )
        if batches and summary["counts"]["attention_needed"]:
            # The run reports the plan's summary: it is bound into the plan with its first batch.
            batches[0]["plan_oversized"] = summary["counts"]
        # 0.7.88 (part A): every batch's recovery need against the limits, cumulatively.
        forecast = self._service._recovery_forecast(
            [
                need
                for need in (_recovery_need(item.get("recovery_need")) for item in batches)
                if need is not None
            ]
        )
        _attach_forecast(batches, forecast)
        attention = list(summary["attention"])
        playlist_attention = next(
            (
                str(item["message"])
                for item in oversized
                if item["code"] == "local_playlist_preview_required"
            ),
            None,
        )
        if playlist_attention:
            attention.append(playlist_attention)
        if forecast is not None and (
            forecast.get("status") in {"exceeds", "unavailable"} or forecast.get("low_disk_warning")
        ):
            attention.append(str(forecast.get("headline")))
        authority = self._duplicates_authority(
            [_bound_duplicates_batch(item) for item in batches],
            protected=protected,
            synchronize_plex=synchronize_plex,
        )
        confirmation = plan_digest(authority) if batches else None
        unreadable = sum(int(refused_total.get(code, 0)) for code in TRANSIENT_DUPLICATE_REFUSALS)
        plex_note: dict[str, Any] = {}
        if unreadable:
            # 0.7.98 part B: first, not buried in refused_by_reason. The 0.7.98
            # merge counts part A's user_data_unreadable too.
            plex_note = {
                "headline": (
                    f"Plex did not answer, so the preview refused {unreadable} groups "
                    f"whose playlists or user data it could not read. Preview again when "
                    f"Plex answers, or use a tracked run that waits for Plex to return."
                ),
                "plex_unavailable": {
                    "groups_refused": unreadable,
                    "health": self._service._plex_health_document(
                        self._settings(), _plex_tracker(), None
                    )["availability"],
                },
            }
        standing_document = standing_summary(standing)
        return {
            **({"headline": playlist_attention} if playlist_attention and not batches else {}),
            # 0.8.0: a stale report is said first.
            **({"report_stale": stale, "headline": stale["headline"]} if stale else {}),
            **plex_note,
            "read_only": True,
            "confirmation_id": confirmation,
            "preview_id": confirmation,
            **(
                {
                    "left_out_groups": left_out_groups,
                    "changed_groups": [],
                    "remove_paths": remove_paths,
                }
                if protected
                else {}
            ),
            # 0.8.0: the groups skipped as standing refusals, in one line.
            "standing_refusal_summary": standing_document,
            # 0.7.87: what did not fit one batch, first and with its counts (never silent).
            "oversized_summary": summary["counts"],
            "attention": attention,
            # 0.7.88 (part A): the batches against the recovery limits (None: no backup
            # directory or nothing goes to recovery).
            "recovery_forecast": forecast,
            **({"pattern_details": pattern_details} if allowed_group_ids is not None else {}),
            "batches": batches,
            "batch_count": len(batches),
            "group_count": sum(int(item.get("group_count") or 0) for item in batches),
            "files_removed": sum(int(item.get("files_removed") or 0) for item in batches),
            "proposals_removed": sum(int(item.get("proposals_removed") or 0) for item in batches),
            "bytes_freed": sum(int(item.get("bytes_freed") or 0) for item in batches),
            "named_count": len(requested),
            "not_current_inventory": not_current,
            # 0.8.61: the named files left out because they hold a video track (never removed).
            "video_tracks": {
                "setting": videos.policy,
                "left_out": len(left_out_video),
                # 0.8.62 (T0994): of them, those whose tracks could not be read.
                "unknown": sum(bool(entry.get("unknown")) for entry in left_out_video),
                "files": left_out_video[:MAX_LISTED_VIDEO_FILES],
            },
            "added_album_files": added,
            "not_grouped_count": not_grouped,
            "component_count": plan.component_count,
            "batches_without_removals": nothing,
            "oversized": oversized,
            "split_components": [component.document() for component in plan.split],
            "groups_spanning_batches": [
                link.document() for link in cut_links[:MAX_LISTED_CUT_GROUPS]
            ],
            "groups_spanning_batches_truncated": len(cut_links) > MAX_LISTED_CUT_GROUPS,
            "refused_by_reason": dict(sorted(refused_total.items())),
            "standing_refusals": [
                {key: value for key, value in refusal.items() if key != "path_keys"}
                for refusal in standing
            ],
            "standing_refusal_count": len(standing),
            # 0.8.0: transient standing refusals expired by this read.
            "expired_transient_refusals": expired,
            "expired_transient_refusal_count": len(expired),
            "synchronize_plex": synchronize_plex,
            "settings": settings,
            "split_settings": split_settings,
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "next_step": (
                "Confirm the preview with the duplicate removal batches shown here."
                if batches
                else None
            ),
        }

    def _plex_unavailable(self, *, checked: str) -> dict[str, Any] | None:
        """0.7.98 part B: None while Plex answers, else what the run says about the
        outage (since when, the last cause, the next steps)."""

        if self._service.plex_answers():
            return None
        health = self._service._plex_health_document(self._settings(), _plex_tracker(), None)
        availability = health["availability"]
        since = availability.get("unavailable_since")
        return {
            "message": (
                "Plex unavailable: the duplicates run cannot read the Plex playlists"
                + (f" (not answering since {since})" if since else "")
                + "; it pauses and resumes when Plex answers."
            ),
            "checked": checked,
            "availability": availability,
            "next_steps": availability.get("next_steps") or [],
        }

    def _paused_for_plex(self, outage: Mapping[str, Any], *, named: int) -> dict[str, Any]:
        """A preview paused by a Plex outage: nothing planned, nothing remembered."""

        return {
            "headline": str(outage["message"]),
            "paused": True,
            "stop_reason": DUPLICATES_PLEX_UNREACHABLE,
            "plex_unavailable": dict(outage),
            "read_only": True,
            "confirmation_id": None,
            "preview_id": None,
            "batches": [],
            "batch_count": 0,
            "named_count": named,
            "next_step": (
                "A tracked run can resume the preview automatically when Plex answers. "
                "For a direct preview, try again once Plex is available."
            ),
        }

    def _duplicate_refusal(
        self, group: Mapping[str, Any], code: str, rows_by_key: Mapping[str, Any]
    ) -> list[Refusal]:
        members = [
            str(member.get("path"))
            for member in cast(list[dict[str, Any]], group.get("members") or [])
            if member.get("path")
        ]
        if len(members) < 2:
            return []
        identity = self._members_identity(members, rows_by_key)
        if identity is None:
            return []
        message = next(
            (
                str(item.get("message"))
                for item in cast(list[dict[str, Any]], group.get("refused") or [])
                if item.get("code") == code
            ),
            None,
        )
        return [
            Refusal(
                item=normalize_path(Path(member)),
                code=code,
                identity=identity,
                message=message,
                detail={"members": members, "group_id": group.get("group_id")},
            )
            for member in members
        ]

    @staticmethod
    def _members_identity(members: Sequence[str], rows_by_key: Mapping[str, Any]) -> str | None:
        state = []
        for member in sorted(members, key=str.casefold):
            row = rows_by_key.get(normalize_path(Path(member)))
            if row is None:
                return None
            state.append((normalize_path(Path(member)), row.size_bytes, row.modified_time_ns))
        return state_identity(*state)

    def _standing_duplicate_refusals(
        self,
        rows: Sequence[Any],
        retry_refused: bool,
        *,
        expired: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        if not self._skip_standing(retry_refused) or not rows:
            return []
        settings = self._settings()
        rows_by_key = {normalize_path(Path(row.path)): row for row in rows}
        # Each remembered group refusal is checked against its members' state now: it stands
        # while every member is unchanged (the same size and modification time in the Library).
        remembered = self.memory.remembered(
            DUPLICATES, rows_by_key, max_age_days=self._memory_days()
        )
        # 0.8.0: a transient refusal never stands; records of one from before
        # 0.7.98 are expired as they are read (duplicates_transient_refusals).
        if settings.duplicates_transient_refusals == "expire_on_read":
            transient = {
                item: refusal
                for item, refusal in remembered.items()
                if refusal.code in TRANSIENT_DUPLICATE_REFUSALS
            }
            if transient:
                self.memory.record(
                    DUPLICATES, cleared=list(transient), max_age_days=self._memory_days()
                )
                remembered = {
                    item: refusal for item, refusal in remembered.items() if item not in transient
                }
                if expired is not None:
                    expired.extend(
                        {
                            "item": item,
                            "code": refusal.code,
                            "group_id": refusal.detail.get("group_id"),
                            "first_seen": refusal.first_seen,
                            "last_seen": refusal.last_seen,
                        }
                        for item, refusal in transient.items()
                    )
        # 0.8.0: members the call did not name, read from the database, so a
        # group refused with members another plan's album expansion added still stands.
        lookup: dict[str, Any] = dict(rows_by_key)
        if settings.duplicates_standing_refusal_members == "all_members":
            missing = sorted(
                {
                    normalize_path(Path(str(value)))
                    for refusal in remembered.values()
                    for value in cast(list[Any], refusal.detail.get("members") or [])
                }
                - set(lookup)
            )
            if missing:
                for row in load_rows(
                    self._service.session_factory, paths=[Path(key) for key in missing]
                ):
                    lookup[normalize_path(Path(row.path))] = row
        groups: dict[str, dict[str, Any]] = {}
        for refusal in remembered.values():
            members = [str(value) for value in cast(list[Any], refusal.detail.get("members") or [])]
            identity = self._members_identity(members, lookup) if members else None
            if identity is None or identity != refusal.identity:
                continue
            key = state_identity(*sorted(normalize_path(Path(member)) for member in members))
            groups.setdefault(
                key,
                {
                    "code": refusal.code,
                    "message": refusal.message,
                    "members": members,
                    "group_id": refusal.detail.get("group_id"),
                    "first_seen": refusal.first_seen,
                    "last_seen": refusal.last_seen,
                    "count": refusal.count,
                    "path_keys": [normalize_path(Path(member)) for member in members],
                },
            )
        return list(groups.values())

    def _duplicates_authority(
        self,
        batches: Sequence[BoundBatch],
        *,
        synchronize_plex: bool,
        protected: set[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "operation": "library.duplicates.remove.batches",
            **({"kept_paths": sorted(protected)} if protected else {}),
            "batches": [batch.authority() for batch in batches],
            "synchronize_plex": bool(synchronize_plex),
            "settings": self._duplicate_settings(),
        }

    def execute_duplicates(
        self,
        batches: object,
        *,
        confirmation_id: str,
        synchronize_plex: bool = True,
        kept_paths: Sequence[Path] = (),
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        operation_run_id: str | None = None,
        previous_result: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run a confirmed plan batch by batch (see the module)."""

        bound = bound_batches(batches)
        synchronize_plex = synchronize_plex and self._settings().plex_sync_mode != "prepare"
        protected = {normalize_path(_absolute(path)) for path in kept_paths}
        if len(protected) != len(kept_paths):
            from beatneat.ui.messages_duplicates import DUP_KEEP_FILES

            raise ValueError(DUP_KEEP_FILES.text)
        authority = self._duplicates_authority(
            bound, synchronize_plex=synchronize_plex, protected=protected
        )
        if plan_digest(authority) != confirmation_id:
            raise ValueError(
                "The batches or the batch settings changed since the plan's preview; nothing "
                "was removed. Preview again."
            )
        started = time.monotonic()
        previous = _continued_duplicate_batches(bound, previous_result)
        previous_id = previous_result.get("batch_run_id") if previous_result is not None else None
        if previous_result is not None and (
            not isinstance(previous_id, str)
            or len(previous_id) != 32
            or any(char not in "0123456789abcdef" for char in previous_id)
        ):
            raise ValueError("The previous removal checkpoint lacks its Undo identifier.")
        batch_run_id = str(previous_id or operation_run_id or uuid4().hex)
        total = sum(len(batch.paths) for batch in bound)
        report = BatchFailures(self._settings(), total, "duplicates")
        # Only a batch with no removal or transfer can be entered again. Revalidate the
        # original plan in full, omitting the files that already failed at the move.
        if previous and previous[-1].get("resume_in_batch"):
            partial = previous.pop()
            report.failed_removals = {
                str(entry["path"]): entry
                for group in partial["groups"]
                for entry in group["failed"]
            }
        outcomes = _Outcomes(batches=previous)
        done = sum(int(batch["path_count"]) for batch in previous)
        run_ids = [str(batch["run_id"]) for batch in previous if batch.get("run_id")]
        removed = sum(int(batch.get("files_removed") or 0) for batch in previous)
        failed = sum(int(batch.get("files_failed") or 0) for batch in previous)
        bytes_freed = sum(int(batch.get("bytes_freed") or 0) for batch in previous)
        refusals: list[Refusal] = []
        cleared: list[str] = []
        removed_paths = [
            Path(str(entry["path"]))
            for batch in previous
            for group in batch.get("groups") or []
            for entry in group.get("removed") or []
        ]
        capacity: _CapacityRoom | None = None
        plex_outage: dict[str, Any] | None = None

        def recorded(document: dict[str, Any]) -> None:
            nonlocal done
            outcomes.add(document)
            done += int(document["path_count"])
            if progress is not None:
                progress(done, total, "Checked the next confirmed batch.")

        if progress is not None:
            progress(done, total, "Checking the confirmed duplicate removal batches.")
        start_at = len(previous)
        report.done = report.start = 0
        planned_counts = [
            int(entry["files_removed"])
            if type(entry.get("files_removed")) is int
            and 0 <= entry["files_removed"] <= len(batch.paths)
            else len(batch.paths)
            for batch, entry in zip(bound, cast(list[dict[str, Any]], batches), strict=True)
        ]
        left_in_batch = 0
        preview_required = False
        for position, batch in enumerate(bound[start_at:], start=start_at):
            if _cancelled(is_cancelled):
                outcomes.stop_reason = "cancelled"
                break
            document: dict[str, Any] = {"index": position, "path_count": len(batch.paths)}
            if batch.split_component is not None:
                # 0.7.87: a batch of a split component and the files it holds.
                document["split_component"] = batch.split_component
                document["held_count"] = len(batch.held_paths)
            if capacity is not None and not capacity.fits(batch.recovery_need):
                # 0.7.88 (part A): it would exceed the room the refusal measured.
                capacity.not_attempted += 1
                document.update(status="capacity_not_attempted", refusal="recovery_capacity")
                if batch.recovery_need is not None:
                    document["recovery_need"] = _need_document(batch.recovery_need)
                recorded(document)
                continue
            before_files = report.done
            try:
                with report.listen():
                    result = self._service._duplicate_copies().execute(
                        paths=[Path(path) for path in batch.paths],
                        confirmation_id=batch.confirmation_id,
                        synchronize_plex=synchronize_plex,
                        batch_run_id=batch_run_id,
                        # 0.7.86: the removed copies' folders are rescanned once after the run.
                        rescan_removed_folders=False,
                        held_paths=[Path(path) for path in batch.held_paths],
                        **_bulk_keeps(_batch_keeps(batch.paths, protected)),
                    )
            except ValueError as exc:
                # A preflight ceiling is an ordinary refusal before any backup.
                # Its advice mentions backups, but no copy has failed.
                from beatneat.automation.service import _RecoveryCapacityBlocked

                if not isinstance(exc, _RecoveryCapacityBlocked) and unsafe(exc):
                    report.record(exc)
                    outcomes.stop_reason = report.reason
                    recorded({**document, "status": "failed", "detail": str(exc)})
                    break
                settings_now = self._settings()
                if (
                    settings_now.plex_enabled
                    and settings_now.duplicates_plex_outage == "pause_and_resume"
                    and (outage := self._plex_unavailable(checked="during the run")) is not None
                ):
                    # 0.7.98 part B: the batch's re-plan could not read the Plex
                    # playlists; the run pauses here with this and the later batches kept and
                    # is resumed when Plex answers (a batch that ran re-plans as changed).
                    outcomes.stop_reason = DUPLICATES_PLEX_UNREACHABLE
                    plex_outage = outage
                    break
                report.record(skipped=True, count=planned_counts[position])
                document.update(status=_refusal_status(exc), detail=str(exc))
                assessment = getattr(exc, "assessment", None)
                if isinstance(assessment, RecoveryCapacityAssessment):
                    # 0.7.88 (part A): refused at the recovery limit; later batches are
                    # attempted only when they fit the room this check measured.
                    document["refusal"] = "recovery_capacity"
                    capacity = _CapacityRoom.from_assessment(
                        position,
                        str(exc),
                        cast(dict[str, Any], jsonable(assessment)),
                        str(self._settings().recovery_limit_mode),
                    )
                recorded(document)
                continue
            except Exception as exc:
                document.update(status="failed", detail=str(exc) or type(exc).__name__)
                recorded(document)
                if report.record(exc, batch=True, count=max(1, planned_counts[position])) == "stop":
                    outcomes.stop_reason = report.reason
                    break
                continue
            if report.done == before_files:
                report.record(count=int(result.get("files_removed") or 0))
                report.record(result, count=int(result.get("files_failed") or 0))
            left_in_batch = int(result.get("not_started_count") or 0)
            run_ids.append(str(result.get("run_id")))
            removed += int(result.get("files_removed") or 0)
            failed += int(result.get("files_failed") or 0)
            bytes_freed += int(result.get("bytes_freed") or 0)
            for group in cast(list[dict[str, Any]], result.get("groups") or []):
                for entry in cast(list[dict[str, Any]], group.get("removed") or []):
                    cleared.append(normalize_path(Path(str(entry.get("path")))))
                    removed_paths.append(Path(str(entry.get("path"))))
            document.update(
                status="completed",
                run_id=result.get("run_id"),
                result_status=result.get("status"),
                group_count=result.get("group_count"),
                files_removed=result.get("files_removed"),
                proposals_removed=result.get("proposals_removed", 0),
                files_failed=result.get("files_failed"),
                bytes_freed=result.get("bytes_freed"),
                plex_sync=result.get("plex_sync"),
                # 0.8.0: the carries of this batch are journaled under its run id.
                user_data_journal_run_id=result.get("run_id"),
                groups=[
                    batch_group_receipt(group)
                    for group in cast(list[dict[str, Any]], result.get("groups") or [])
                ],
            )
            if left_in_batch and report.reason == "failure_threshold":
                if (
                    not result.get("files_removed")
                    and not result.get("metadata_carry")
                    and not (result.get("user_data_carry") or {}).get("carries")
                    and result.get("files_failed")
                ):
                    document["resume_in_batch"] = True
                else:
                    preview_required = True
                    if position + 1 == len(bound):
                        report.reason = "preview_required"
            for key in ("companion_completed", "companion_failed"):
                if companions := result.get(key):
                    document[key] = companions
            recorded(document)
            if report.reason or result.get("cancelled"):
                outcomes.stop_reason = report.reason or "cancelled"
                break
            if capacity is not None:
                capacity.take(batch.recovery_need)
        report.total = report.done + left_in_batch + sum(planned_counts[len(outcomes.batches) :])
        for position in range(len(outcomes.batches), len(bound)):
            outcomes.add(
                {"index": position, "path_count": len(bound[position].paths), "status": "not_run"}
            )
        if cleared or refusals:
            self.memory.record(
                DUPLICATES, refusals, cleared=cleared, max_age_days=self._memory_days()
            )
        # 0.7.86: the folders every removed copy left, once for the whole run (deduplicated
        # across batches), then Plex is verified to list the removed paths no longer.
        plex_rescan: dict[str, Any] | None = None
        if (
            not report.reason
            and synchronize_plex
            and removed_paths
            and self._settings().plex_enabled
        ):
            if progress is not None:
                progress(done, total, "Updating Plex for the confirmed removals.")
            plex_rescan = self._service._plex_folder_rescan().run(
                removed_paths,
                kind="removed",
                origin="library.duplicates.remove.batches.execute",
                is_cancelled=is_cancelled,
            )
        # 0.7.87: the plan's oversized summary (bound into the plan with its first batch).
        plan_oversized = next(
            (dict(batch.plan_oversized) for batch in bound if batch.plan_oversized), None
        )
        paused: dict[str, Any] = {}
        if plex_outage is not None:
            paused = {
                "headline": str(plex_outage["message"]),
                "paused": True,
                "plex_unavailable": plex_outage,
            }
        # 0.8.0: where the run's user-data carries are journaled.
        journal_runs = [
            str(item["user_data_journal_run_id"])
            for item in outcomes.batches
            if item.get("user_data_journal_run_id")
        ]
        return {
            **paused,
            **report.document(
                "paused" if plex_outage is not None else outcomes.status(), outcomes.stop_reason
            ),
            **({"preview_required": True} if preview_required else {}),
            "oversized_summary": plan_oversized,
            "batches_from_split_components": sum(
                1 for batch in bound if batch.split_component is not None
            ),
            "held_files": sum(len(batch.held_paths) for batch in bound),
            "batch_run_id": batch_run_id,
            "plex_rescan": plex_rescan,
            "operation_id": batch_run_id,
            "run_ids": run_ids,
            "batches": outcomes.batches,
            "batch_count": len(bound),
            "batches_completed": sum(item["status"] == "completed" for item in outcomes.batches),
            "batches_changed": sum(item["status"] == "batch_changed" for item in outcomes.batches),
            "batches_failed": sum(item["status"] == "failed" for item in outcomes.batches),
            # 0.7.88 (part A): the recovery-limit refusal and the batches not attempted after it.
            "batches_refused_capacity": sum(
                item.get("refusal") == "recovery_capacity" and item["status"] == "batch_refused"
                for item in outcomes.batches
            ),
            "batches_not_attempted_capacity": sum(
                item["status"] == "capacity_not_attempted" for item in outcomes.batches
            ),
            "recovery_capacity": None if capacity is None else capacity.document(),
            "files_removed": removed,
            "proposals_removed": sum(
                int(batch.get("proposals_removed") or 0)
                for batch in outcomes.batches
                if batch.get("status") == "completed"
            ),
            "files_failed": failed,
            "bytes_freed": bytes_freed,
            "user_data_journal": {
                "run_ids": journal_runs,
                "operation": "library.duplicates.user_data.journal",
                "arguments": {"duplicates_run_id": batch_run_id},
                "note": (
                    "Each batch's user-data transfers are recorded under its run ID. Open "
                    "the duplicate removal's user-data journal to see every transfer."
                ),
            },
            "undo": {
                "available": removed > 0,
                "operation": "library.recovery.restore.preview",
                "arguments": {"run_ids": [batch_run_id]},
                "note": (
                    "Use the batch run ID to preview restoring every copy this run moved "
                    "to managed recovery. Undo also reverses the associated metadata "
                    "transfers."
                ),
            },
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    # -- Full Auto -----------------------------------------------------------------------------

    def _full_auto_settings(self) -> dict[str, Any]:
        settings = self._settings()
        return {
            "full_auto_batch_size": settings.full_auto_batch_size,
            **policy_settings(settings),
        }

    def _inventory(self, paths: Sequence[Path]) -> dict[str, dict[str, Any]]:
        keys = list(dict.fromkeys(normalize_path(_absolute(path)) for path in paths))
        found: dict[str, dict[str, Any]] = {}
        with self._service.session_factory() as session:
            for start in range(0, len(keys), _CHUNK):
                chunk = keys[start : start + _CHUNK]
                names = ",".join(f":p{position}" for position in range(len(chunk)))
                rows = session.execute(
                    text(
                        "SELECT normalized_path, path, size_bytes, modified_time_ns, album, "
                        "album_artist, artist, current_fingerprint_id, status "
                        "FROM inventory_records "
                        f"WHERE normalized_path IN ({names})"  # nosec B608 # bound names only
                    ),
                    {f"p{position}": value for position, value in enumerate(chunk)},
                )
                for row in rows:
                    if str(row.status) in {"unavailable", "error"}:
                        continue
                    found[str(row.normalized_path)] = {
                        "path": str(row.path),
                        "size_bytes": int(row.size_bytes),
                        "modified_time_ns": int(row.modified_time_ns),
                        "album": row.album,
                        "album_artist": row.album_artist,
                        "artist": row.artist,
                        "fingerprint_id": row.current_fingerprint_id,
                    }
        return found

    @staticmethod
    def _full_auto_units(row: Mapping[str, Any]) -> tuple[str, ...]:
        units: list[str] = []
        album = " ".join(str(row.get("album") or "").split()).casefold()
        if album:
            folder = str(Path(str(row["path"])).parent).casefold()
            units.append(f"folder_album:{folder}|{album}")
            owner = " ".join(
                str(row.get("album_artist") or row.get("artist") or "").split()
            ).casefold()
            # One album of one album artist across folders (disc folders, other copies): Plex
            # groups an album by its album artist and title. Not for Various Artists (or no
            # album artist): such compilations share titles ("Greatest Hits") across folders.
            if owner and fold_name(owner) not in _GENERIC_OWNERS:
                units.append(f"artist_album:{owner}|{album}")
        if row.get("fingerprint_id") is not None:
            units.append(f"fingerprint:{row['fingerprint_id']}")
        return tuple(units)

    def _full_auto_authority(
        self,
        batches: Sequence[BoundBatch],
        *,
        naming_template: str | None,
        path_update_mode: str | None,
        artwork_choice_paths: Sequence[str],
    ) -> dict[str, Any]:
        return {
            "operation": "library.full_auto.batches",
            "batches": [batch.authority() for batch in batches],
            "naming_template": naming_template,
            "path_update_mode": path_update_mode,
            "artwork_choice_paths": sorted(dict.fromkeys(artwork_choice_paths), key=str.casefold),
            "settings": self._full_auto_settings(),
        }

    @staticmethod
    def _choices_for(
        choices: Mapping[str, Mapping[str, Any]] | None, paths: Sequence[str]
    ) -> dict[str, Mapping[str, Any]] | None:
        if not choices:
            return None
        wanted = {normalize_path(_absolute(path)) for path in paths}
        subset = {
            key: value for key, value in choices.items() if normalize_path(_absolute(key)) in wanted
        }
        return subset or None

    def preview_full_auto(
        self,
        paths: Sequence[Path],
        *,
        naming_template: str | None = None,
        path_update_mode: str | None = None,
        artwork_choices: Mapping[str, Mapping[str, Any]] | None = None,
        retry_refused: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Plan and preview Full Auto for any number of files (read-only)."""

        if not paths:
            raise ValueError("Choose at least one file.")
        started = time.monotonic()
        settings = self._full_auto_settings()
        requested: dict[str, None] = {}
        rows: dict[str, dict[str, Any]] = {}
        for start in range(0, len(paths), _CHUNK):
            if _cancelled(is_cancelled):
                return {"cancelled": True, "read_only": True}
            part = paths[start : start + _CHUNK]
            requested.update(dict.fromkeys(normalize_path(_absolute(path)) for path in part))
            rows.update(self._inventory(part))
        not_current = [key for key in requested if key not in rows]
        identities = {
            key: f"{rows[key]['size_bytes']}:{rows[key]['modified_time_ns']}"
            for key in requested
            if key in rows
        }
        standing = (
            self.memory.standing(FULL_AUTO, identities, max_age_days=self._memory_days())
            if self._skip_standing(retry_refused)
            else {}
        )
        items = [
            PlanItem(key=rows[key]["path"], units=self._full_auto_units(rows[key]))
            for key in requested
            if key in rows and key not in standing
        ]
        sizes = {key: int(row["size_bytes"]) for key, row in rows.items()}
        del rows
        plan = plan_batches(
            items,
            max_weight=int(settings["full_auto_batch_size"]),
            hard_max_weight=FULL_AUTO_HARD_MAX,
        )
        batches: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        refusals: list[Refusal] = []
        root_of = volume_root_finder()
        done = 0
        for batch in plan.batches:
            if _cancelled(is_cancelled):
                return {"cancelled": True, "read_only": True}
            try:
                preview = self._service.preview_full_auto(
                    [Path(path) for path in batch.items],
                    naming_template=naming_template,
                    path_update_mode=cast(Any, path_update_mode),
                    artwork_choices=self._choices_for(artwork_choices, batch.items),
                )
            except ValueError as exc:
                failures.append(
                    {
                        "items": list(batch.items[:20]),
                        "item_count": len(batch.items),
                        "message": str(exc),
                    }
                )
                continue
            for refusal in cast(list[dict[str, Any]], preview.get("write_refusals") or []):
                key = normalize_path(Path(str(refusal.get("path"))))
                if key in identities and not self._transient_refusal(refusal, root_of):
                    refusals.append(
                        Refusal(
                            item=key,
                            code="write_refused",
                            identity=identities[key],
                            message=str(refusal.get("message") or refusal.get("reason") or "")
                            or None,
                        )
                    )
            confirmation = preview.get("preview") or {}
            companion_moves = (confirmation.get("full_auto") or confirmation).get(
                "companion_moves", []
            )
            companion_sizes = {
                move["source"]["path"]: move["source"]["size_bytes"]
                for proposal in companion_moves
                for move in proposal["companions"]
            }
            cue_holds = [
                row
                for scope in (confirmation, confirmation.get("full_auto") or {})
                for row in scope.get("cue_sheet_holds", ())
            ]
            batches.append(
                {
                    "index": len(batches),
                    "paths": list(batch.items),
                    "path_count": len(batch.items),
                    "confirmation_id": preview["confirmation_id"],
                    "write_refused_count": preview.get("write_refused_count", 0),
                    **move_warnings.combined_preview(
                        [confirmation, confirmation.get("full_auto") or {}]
                    ),
                    **({"companion_moves": companion_moves} if companion_moves else {}),
                    **({"cue_sheet_holds": cue_holds} if cue_holds else {}),
                    "component_count": len(batch.components),
                    # 0.7.88 (part A): one full-file backup per track it may write (an upper
                    # bound: a track Full Auto does not write needs none).
                    "recovery_need": _need_document(
                        (
                            len(batch.items) + len(companion_sizes),
                            sum(sizes[normalize_path(_absolute(path))] for path in batch.items)
                            + sum(companion_sizes.values()),
                        )
                    ),
                }
            )
            done += len(batch.items)
            if progress is not None:
                progress(done, len(items), f"Previewed Full Auto batch {len(batches)}")
        if plan.batches and not batches and failures:
            raise ValueError(str(failures[0]["message"]))
        if refusals:
            self.memory.record(FULL_AUTO, refusals, max_age_days=self._memory_days())
        forecast = self._service._recovery_forecast(
            [
                need
                for need in (_recovery_need(item.get("recovery_need")) for item in batches)
                if need is not None
            ]
        )
        _attach_forecast(batches, forecast)
        choice_paths = [str(key) for key in (artwork_choices or {})]
        authority = self._full_auto_authority(
            [BoundBatch(tuple(item["paths"]), str(item["confirmation_id"])) for item in batches],
            naming_template=naming_template,
            path_update_mode=path_update_mode,
            artwork_choice_paths=choice_paths,
        )
        confirmation = plan_digest(authority) if batches else None
        history = move_warnings.combined_preview(batches)
        return {
            "read_only": True,
            **history,
            "confirmation_id": confirmation,
            "preview_id": confirmation,
            "batches": batches,
            "batch_count": len(batches),
            "track_count": sum(len(item["paths"]) for item in batches),
            "named_count": len(requested),
            "not_current_inventory": not_current,
            "component_count": plan.component_count,
            "oversized": [component.document() for component in plan.oversized],
            "batch_preview_failures": failures,
            "standing_refusals": [refusal.document() for refusal in standing.values()],
            "standing_refusal_count": len(standing),
            "write_refused_count": sum(int(item["write_refused_count"] or 0) for item in batches),
            # 0.7.88 (part A): the batches against the recovery limits (an upper bound).
            "recovery_forecast": forecast,
            "settings": settings,
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "warning": (
                "Full Auto may approve proposals, embed artwork, update managed tags and rename "
                "or move files, batch by batch, as each batch's preview binds them."
                + (f" {history['media_server_warning']}" if history else "")
            ),
            "next_step": (
                (
                    "Confirm the Full Auto batches with the same naming template, path choice "
                    "and reviewed covers."
                )
                if batches
                else None
            ),
        }

    def execute_full_auto(
        self,
        batches: object,
        *,
        confirmation_id: str,
        naming_template: str | None = None,
        path_update_mode: str | None = None,
        artwork_choices: Mapping[str, Mapping[str, Any]] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        event_callback: Callable[[dict[str, Any]], None] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        keep_item_details: bool = False,
    ) -> dict[str, Any]:
        """Run a confirmed Full Auto plan batch by batch (see the module).

        ``keep_item_details`` (internal, 0.7.82 part A's tranche job): each item is Full Auto's
        whole item (with ``batch``) instead of the compact one, for the job's per-item receipt and
        its pilot verification.
        """

        bound = bound_batches(batches)
        authority = self._full_auto_authority(
            bound,
            naming_template=naming_template,
            path_update_mode=path_update_mode,
            artwork_choice_paths=[str(key) for key in (artwork_choices or {})],
        )
        if plan_digest(authority) != confirmation_id:
            raise ValueError(
                "The batches, the naming override, the artwork choices or the batch settings "
                "changed since the plan's preview; nothing was written. Preview again."
            )
        started = time.monotonic()
        batch_run_id = uuid4().hex
        outcomes = _Outcomes()
        total = sum(len(batch.paths) for batch in bound)
        report = BatchFailures(self._settings(), total, "full_auto")
        pending: dict[str, dict[str, Any]] = {
            batch.confirmation_id: {"paths": list(batch.paths)} for batch in bound
        }
        unchecked: list[str] = []
        changed_songs: dict[int, str] = {}
        if report.previous:
            from beatneat.ui.messages_write_safety import FILE_AGAIN

            saved = report.previous.get("full_auto_remaining")
            if (
                report.previous.get("full_auto_plan") != confirmation_id
                or not isinstance(saved, dict)
                or not saved
                or not saved.keys() <= pending.keys()
            ):
                raise ValueError(FILE_AGAIN())
            pending = dict(saved)
            report.done = report.start = total - sum(len(row["paths"]) for row in pending.values())
        recording_notice = FullAutoRecordingNotice(
            self._service.session_factory, (path for batch in bound for path in batch.paths)
        )
        items: list[dict[str, Any]] = []
        review_servers: set[str] = set()
        counts: dict[str, int] = {}
        path_lists: dict[str, list[str]] = {}
        refusals: list[Refusal] = []
        # Used only for refusal memory, never passed to the batch writer.
        root_of = volume_root_finder()
        cleared: list[str] = []
        capacity: _CapacityRoom | None = None
        # 0.7.94 (part A, F9): each batch's phase times, summed for the run.
        timings: list[dict[str, Any]] = []
        # 0.7.94 (part A, F2): the next batch writes while this one's Plex tail runs
        # (full_auto_plex_tail overlap_next_batch; folders disjoint; one tail at a time).
        overlap = (
            not report.per_file
            and not report.previous
            and len(bound) > 1
            and self._settings().full_auto_plex_tail == "overlap_next_batch"
        )
        offsets: list[int] = []
        running = 0
        for batch in bound:
            offsets.append(running)
            running += len(batch.paths)

        def call(position: int, batch: BoundBatch) -> Callable[[], dict[str, Any]]:
            before = offsets[position]

            def batch_progress(index: int, _total: int, path: Path) -> None:
                if progress is not None:
                    progress(before + index, total, str(path))

            def run() -> dict[str, Any]:
                report.changed_song = None
                with report.listen():
                    return self._service.execute_full_auto(
                        [Path(path) for path in batch.paths],
                        _recording_notice=recording_notice,
                        confirmation_id=batch.confirmation_id,
                        naming_template=naming_template,
                        path_update_mode=cast(Any, path_update_mode),
                        progress=batch_progress,
                        is_cancelled=is_cancelled,
                        event_callback=event_callback,
                        artwork_choices=self._choices_for(artwork_choices, batch.paths),
                    )

            return run

        def consume(
            position: int,
            batch: BoundBatch,
            identities: Mapping[str, str],
            outcome: dict[str, Any] | BaseException,
            tail: dict[str, Any] | None = None,
        ) -> bool:
            """One batch's result into the run's; False when the run stops after it."""

            nonlocal capacity
            document: dict[str, Any] = {"index": position, "path_count": len(batch.paths)}
            if tail is not None:
                document["plex_tail"] = tail
            size = len(batch.paths)
            if isinstance(outcome, ValueError) and not unsafe(outcome):
                if report.previous:
                    unchecked.extend(batch.paths)
                    if report.changed_song is not None:
                        from beatneat.ui.messages_full_auto import CONTINUE_CHANGED

                        changed_songs[position] = CONTINUE_CHANGED(name=report.changed_song)
                else:
                    report.record(skipped=True, count=size)
                    pending.pop(batch.confirmation_id, None)
                document.update(status=_refusal_status(outcome), detail=str(outcome))
                outcomes.add(document)
                return True
            if isinstance(outcome, BaseException):
                document.update(status="failed", detail=str(outcome) or type(outcome).__name__)
                outcomes.add(document)
                report.record(outcome, count=size, batch=True)
                outcomes.stop_reason = report.reason
                return not report.reason
            result = outcome
            if result.get("cancelled") or report.policy == "pause":
                # A failure before writing is still work. Use receipts, since the safe
                # order of departures from a folder can differ from the input order.
                key = bound[position].confirmation_id
                completed = {
                    row["path"]
                    for row in result.get("items") or ()
                    if row.get("path") and not row.get("error") and row.get("outcome") != "failed"
                }
                left = [path for path in pending[key]["paths"] if path not in completed]
                if left:
                    pending[key] = {
                        "paths": left,
                        "preview": pending[key].get("preview", result.get("_batch_preview")),
                    }
                else:
                    del pending[key]
            else:
                pending.pop(bound[position].confirmation_id, None)
            # A delegated batch can return receipts without emitting live decisions.
            if not result.get("_reported_files"):
                reported = 0
                errors = 0
                for receipt in result.get("items") or ():
                    failed = bool(receipt.get("error") or receipt.get("outcome") == "failed")
                    report.record(
                        receipt if failed else None,
                        skipped=receipt.get("outcome") in FULL_AUTO_REFUSALS,
                    )
                    reported += 1
                    errors += int(failed)
                missing = min(size - reported, int(result.get("failed_count") or 0) - errors)
                if missing > 0:
                    report.record(result, count=missing)
                    reported += missing
                if not result.get("cancelled"):
                    report.record(count=size - reported)
            review_servers.update(result.get("media_server_review_servers", ()))
            for key, value in result.items():
                if (
                    key.endswith("_count")
                    and isinstance(value, int)
                    and not isinstance(value, bool)
                ):
                    counts[key] = counts.get(key, 0) + value
                elif key.endswith("_paths") and isinstance(value, list):
                    path_lists.setdefault(key, []).extend(str(path) for path in value)
            for item in cast(list[dict[str, Any]], result.get("items") or []):
                compact: dict[str, Any] = (
                    {**item, "batch": position}
                    if keep_item_details
                    else {
                        "batch": position,
                        "path": item.get("path"),
                        "target_path": item.get("target_path"),
                        "outcome": item.get("outcome"),
                        "applied": item.get("applied"),
                        "requires_attention": item.get("requires_attention"),
                        "metadata_operation_id": item.get("metadata_operation_id"),
                        "filename_operation_id": item.get("filename_operation_id"),
                        "artwork_operation_ids": item.get("artwork_operation_ids"),
                        "message": item.get("message"),
                        **{
                            key: item[key]
                            for key in ("path_change_hold", "companion_review", "cue_sheet_hold")
                            if key in item
                        },
                    }
                )
                items.append(compact)
                key = normalize_path(Path(str(item.get("path"))))
                item_outcome = str(item.get("outcome") or "")
                if (
                    item_outcome in FULL_AUTO_REFUSALS
                    and key in identities
                    and not self._transient_refusal(item, root_of)
                ):
                    refusals.append(
                        Refusal(
                            item=key,
                            code=item_outcome,
                            identity=identities[key],
                            message=str(item.get("message") or "")[:300] or None,
                        )
                    )
                elif item.get("applied") or item.get("processed"):
                    cleared.append(key)
            document.update(
                status="completed",
                operation_id=result.get("operation_id"),
                cancelled=bool(result.get("cancelled")),
                applied_count=result.get("applied_count"),
                attention_count=result.get("attention_count"),
                failed_count=result.get("failed_count"),
            )
            if position in changed_songs:
                detail = changed_songs[position]
                document.update(status="batch_changed", message=detail, detail=detail)
            elif result.get("cancelled"):
                document["status"] = "paused" if report.reason == THRESHOLD else "stopped"
            batch_timing = batch_timing_document(result, track_count=len(batch.paths))
            if batch_timing:
                document["timing"] = batch_timing
                timings.append(batch_timing)
            block = result.get("recovery_capacity_block")
            if int(result.get("recovery_capacity_required_count") or 0) and isinstance(
                block, Mapping
            ):
                # 0.7.88 (part A): tracks of this batch stopped at the recovery limit.
                document["recovery_capacity_required_count"] = result.get(
                    "recovery_capacity_required_count"
                )
                capacity = _CapacityRoom.from_assessment(
                    position,
                    "Recovery location limit reached: " + str(block.get("message") or ""),
                    block,
                    str(self._settings().recovery_limit_mode),
                )
            elif capacity is not None:
                capacity.take(batch.recovery_need)
            outcomes.add(document)
            if report.reason:
                outcomes.stop_reason = report.reason
                return False
            if result.get("cancelled"):
                outcomes.stop_reason = "cancelled"
                return False
            return True

        def identities_of(batch: BoundBatch) -> dict[str, str]:
            return {
                key: f"{row['size_bytes']}:{row['modified_time_ns']}"
                for key, row in self._inventory([Path(path) for path in batch.paths]).items()
            }

        def not_attempted(position: int, batch: BoundBatch) -> bool:
            """0.7.88 (part A): a batch whose tracks would each stop at the recovery limit (and
            walk the recovery folder again) is not attempted."""

            if capacity is None or capacity.fits(batch.recovery_need):
                return False
            capacity.not_attempted += 1
            document: dict[str, Any] = {
                "index": position,
                "path_count": len(batch.paths),
                "status": "capacity_not_attempted",
                "refusal": "recovery_capacity",
            }
            if batch.recovery_need is not None:
                document["recovery_need"] = _need_document(batch.recovery_need)
            outcomes.add(document)
            return True

        if not overlap:
            for position, batch in enumerate(bound):
                if _cancelled(is_cancelled):
                    outcomes.stop_reason = "cancelled"
                    break
                if report.previous and batch.confirmation_id not in pending:
                    outcomes.add(
                        {
                            "index": position,
                            "path_count": len(batch.paths),
                            "status": "previously_checked",
                        }
                    )
                    continue
                if report.previous and "preview" in pending[batch.confirmation_id]:
                    from beatneat.ui.messages_full_auto import CONTINUE_CHANGED

                    saved_batch = pending[batch.confirmation_id]
                    try:
                        batch, changed = _remaining_full_auto(batch, saved_batch)
                    except ValueError as exc:
                        unchecked.extend(saved_batch["paths"])
                        outcomes.add(
                            {
                                "index": position,
                                "status": "batch_changed",
                                "path_count": len(saved_batch["paths"]),
                                "detail": str(exc),
                            }
                        )
                        continue
                    unchecked.extend(changed)
                    if changed:
                        changed_songs[position] = CONTINUE_CHANGED(name=Path(changed[0]).name)
                    if not batch.paths:
                        outcomes.add(
                            {
                                "index": position,
                                "status": "batch_changed",
                                "path_count": len(changed),
                                "detail": changed_songs[position],
                            }
                        )
                        continue
                if not_attempted(position, batch):
                    continue
                identities = identities_of(batch)
                outcome: dict[str, Any] | BaseException
                try:
                    outcome = call(position, batch)()
                except Exception as exc:
                    outcome = exc
                if not consume(position, batch, identities, outcome):
                    break
        else:
            self._run_overlapped(
                bound,
                call=call,
                consume=consume,
                identities_of=identities_of,
                not_attempted=not_attempted,
                is_cancelled=is_cancelled,
                outcomes=outcomes,
            )
        for position in range(len(outcomes.batches), len(bound)):
            outcomes.add(
                {"index": position, "path_count": len(bound[position].paths), "status": "not_run"}
            )
        # 0.7.96 part C (tranche_plex_rechecks per_run): the delayed Plex re-checks
        # the batches of a tranche's run left to it, once, after its last batch (also after a
        # stop: the batches that ran still get their re-check).
        run_rechecks: dict[str, Any] | None = None
        deferred = DEFERRED_PLEX_RECHECKS.get()
        if deferred is not None and deferred.mode == "planned_run_end":
            run_rechecks = self._service._planned_run_delayed_rechecks(
                deferred, items if keep_item_details else [], is_cancelled=is_cancelled
            )
        if refusals or cleared:
            self.memory.record(
                FULL_AUTO, refusals, cleared=cleared, max_age_days=self._memory_days()
            )
        if outcomes.status() == "completed" and not unchecked:
            recording_notice.finish()
        written = [
            str(item.get("target_path") or item.get("path"))
            for item in items
            if item.get("applied")
        ]
        summary = report.document(outcomes.status(), outcomes.stop_reason)
        if pending and (summary.get("paused") or outcomes.stop_reason == "cancelled"):
            summary.update(
                file_run="full_auto", full_auto_plan=confirmation_id, full_auto_remaining=pending
            )
        elif report.previous and summary["file_counts"]["not_started"]:
            from beatneat.ui.messages_write_safety import FILE_AGAIN

            summary["status"] = "partial" if items else "failed"
            summary["unchecked_paths"] = unchecked
            summary["continue_error"] = next(iter(changed_songs.values()), FILE_AGAIN())
        return {
            **summary,
            "batch_run_id": batch_run_id,
            "batches": outcomes.batches,
            "batch_count": len(bound),
            "batches_completed": sum(item["status"] == "completed" for item in outcomes.batches),
            "batches_changed": sum(item["status"] == "batch_changed" for item in outcomes.batches),
            "batches_failed": sum(item["status"] == "failed" for item in outcomes.batches),
            # 0.7.88 (part A): the batches not attempted after tracks stopped at the limit.
            "batches_not_attempted_capacity": sum(
                item["status"] == "capacity_not_attempted" for item in outcomes.batches
            ),
            "recovery_capacity": None if capacity is None else capacity.document(),
            "items": items,
            "count": len(items),
            **dict(sorted(counts.items())),
            **move_warnings.summary_counts(
                counts.get("media_server_review_count", 0), review_servers
            ),
            **{key: list(dict.fromkeys(value)) for key, value in sorted(path_lists.items())},
            "written_paths": written,
            "attention_paths": [
                str(item.get("target_path") or item.get("path"))
                for item in items
                if item.get("requires_attention")
            ],
            "plex_check": (
                {"operation": "plex.check", "arguments": {"paths": written}} if written else None
            ),
            # 0.7.94 (part A, F9): the batches' phase times summed, and per track.
            "timing": _with_run_rechecks(run_timing_document(timings), run_rechecks),
            "elapsed_seconds": round(time.monotonic() - started, 3),
            **({"plex_delayed_recheck": run_rechecks} if run_rechecks is not None else {}),
        }

    def _run_overlapped(
        self,
        bound: Sequence[BoundBatch],
        *,
        call: Callable[[int, BoundBatch], Callable[[], dict[str, Any]]],
        consume: Callable[..., bool],
        identities_of: Callable[[BoundBatch], dict[str, str]],
        not_attempted: Callable[[int, BoundBatch], bool],
        is_cancelled: Callable[[], bool] | None,
        outcomes: _Outcomes,
    ) -> None:
        """0.7.94 (part A, F2): the batches of a planned run, each batch's Plex tail beside the
        next batch's writes.

        Each batch runs on a worker thread. When its writes are done (Full Auto's writes-done
        hook) the run starts the next batch, unless the two batches share a folder (the earlier
        batch's scan roots: its files' folders before and after a rename) or the earlier batch
        stopped at the recovery limit, was cancelled or stopped: then it waits for the earlier
        batch to finish. One tail runs at a time (a batch whose writes are done waits for the
        earlier tail before its own). Results are taken in batch order, and the run returns once
        every tail has finished, so a drain, a pause or a cancel waits for the tails as for a
        batch."""

        executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="full-auto-batch")
        tail_slot = threading.Lock()
        queue: list[_OverlappedBatch] = []

        def take(entry: _OverlappedBatch) -> bool:
            outcome: dict[str, Any] | BaseException
            try:
                outcome = entry.future.result()
            except Exception as exc:
                outcome = exc
            tail = entry.tail_document()
            return consume(entry.position, entry.batch, entry.identities, outcome, tail)

        def take_finished(*, wait: bool) -> bool:
            """Take the queue's results in order (``wait``: all of them); False on a stop."""

            while queue and (wait or queue[0].future.done()):
                if not take(queue.pop(0)):
                    for left in queue:
                        with suppress(Exception):
                            left.future.result()  # let it finish: it may have written
                    queue.clear()
                    return False
            return True

        try:
            for position, batch in enumerate(bound):
                if not take_finished(wait=False):
                    return
                if _cancelled(is_cancelled):
                    outcomes.stop_reason = "cancelled"
                    break
                if queue and not queue[-1].may_overlap(batch):
                    # Shared folders, or the earlier batch must finish first: wait for it.
                    waited = time.monotonic()
                    if not take_finished(wait=True):
                        return
                    tail = outcomes.batches[-1].get("plex_tail")
                    if isinstance(tail, dict):
                        tail["next_batch_waited_seconds"] = round(time.monotonic() - waited, 3)
                if not_attempted(position, batch):
                    continue
                entry = _OverlappedBatch(position, batch, identities_of(batch), tail_slot)
                entry.start(executor, call(position, batch))
                if queue and not queue[-1].future.done():
                    # The earlier batch's tail is still running beside this batch's writes.
                    queue[-1].overlapped_with = position
                entry.wait_for_writes()
                queue.append(entry)
            take_finished(wait=True)
        finally:
            for entry in queue:
                with suppress(Exception):
                    entry.future.result()
            executor.shutdown(wait=True)

    # -- the managed-recovery restore -----------------------------------------------------------

    def _restore_settings(self) -> dict[str, Any]:
        settings = self._settings()
        return {
            "recovery_restore_batch_size": settings.recovery_restore_batch_size,
            "recovery_restore_whole_albums": settings.recovery_restore_whole_albums,
            **policy_settings(settings),
        }

    def _removals(
        self, run_ids: Sequence[str], operation_ids: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        """Completed removals (Library Delete or duplicate removal) by run or operation id."""

        found: dict[str, dict[str, Any]] = {}
        kinds = ("duplicate_remove", "library_delete")
        model = DuplicateRecoveryEventModel
        base = select(
            model.operation_id, model.sequence, model.payload_document, model.occurred_at
        ).where(model.transaction_kind.in_(kinds), model.event_type == "COMPLETED")
        with self._service.session_factory() as session:
            places = MovedPlaces(session)
            for first in range(0, len(run_ids), _CHUNK):
                runs = run_ids[first : first + _CHUNK]
                statement = base.where(
                    or_(
                        payload_path("$.details.duplicate_run_id").in_(runs),
                        payload_path("$.details.duplicate_batch_run_id").in_(runs),
                        payload_path("$.details.library_delete_run_id").in_(runs),
                    )
                )
                for operation_id, sequence, payload, when in session.execute(statement):
                    found[str(operation_id)] = _removal(
                        places, str(operation_id), int(sequence), payload, when
                    )
            ids = [value for value in dict.fromkeys(operation_ids) if value not in found]
            for start in range(0, len(ids), _CHUNK):
                chunk = ids[start : start + _CHUNK]
                for operation_id, sequence, payload, when in session.execute(
                    base.where(model.operation_id.in_(chunk))
                ):
                    found[str(operation_id)] = _removal(
                        places, str(operation_id), int(sequence), payload, when
                    )
        return found

    def _album_companions(
        self, removals: Mapping[str, dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """The other removals of each selected removal's album unit in the same run."""

        units = {
            (str(item["album_unit_id"]), str(item["run_id"]))
            for item in removals.values()
            if item.get("album_unit_id") and item.get("run_id")
        }
        if not units:
            return {}
        model = DuplicateRecoveryEventModel
        found: dict[str, dict[str, Any]] = {}
        unit_ids = sorted({unit for unit, _run in units})
        with self._service.session_factory() as session:
            places = MovedPlaces(session)
            for start in range(0, len(unit_ids), _CHUNK):
                chunk = unit_ids[start : start + _CHUNK]
                statement = select(
                    model.operation_id, model.sequence, model.payload_document, model.occurred_at
                ).where(
                    model.transaction_kind.in_(("duplicate_remove", "library_delete")),
                    model.event_type == "COMPLETED",
                    payload_path("$.details.duplicate_album_unit_id").in_(chunk),
                )
                for operation_id, sequence, payload, when in session.execute(statement):
                    removal = _removal(places, str(operation_id), int(sequence), payload, when)
                    if (str(removal.get("album_unit_id")), str(removal.get("run_id"))) in units:
                        found.setdefault(str(operation_id), removal)
        return {key: value for key, value in found.items() if key not in removals}

    def _restored(self, operation_ids: Sequence[str]) -> set[str]:
        model = DuplicateRecoveryEventModel
        restored: set[str] = set()
        ids = list(dict.fromkeys(operation_ids))
        with self._service.session_factory() as session:
            for start in range(0, len(ids), _CHUNK):
                chunk = ids[start : start + _CHUNK]
                statement = select(payload_path("$.details.parent_operation_id")).where(
                    model.transaction_kind == "duplicate_restore",
                    model.event_type == "COMPLETED",
                    payload_path("$.details.parent_operation_id").in_(chunk),
                )
                restored.update(str(value) for (value,) in session.execute(statement) if value)
        return restored

    def _record_refusal(self, path: str) -> str | None:
        """Why the Library's records keep a removed file from coming back (None: they don't). The
        restore gives the file its own record back, and it checks this again."""

        key = normalize_path(Path(path))
        retired = key + RETIRED_PATH_KEY_MARKER
        name = InventoryRecordModel.normalized_path
        with self._service.session_factory() as session:
            found = session.execute(
                select(name, InventoryRecordModel.status).where(
                    # The marker is followed by the record's number.
                    or_(name == key, and_(name >= retired, name < f"{retired}:"))
                )
            )
            records = {str(path_key): str(status) for path_key, status in found}
        if records.get(key, "unavailable") != "unavailable":
            return "path_held_by_another_record"
        return None if "unavailable" in records.values() else "no_inventory_record"

    def _restore_plan(
        self,
        *,
        run_ids: Sequence[str] | None,
        operation_ids: Sequence[str] | None,
        undo_metadata_carry: bool,
        synchronize_plex: bool | None,
        retry_refused: bool,
    ) -> dict[str, Any]:
        runs = [_hex32(value, "run_ids") for value in (run_ids or [])]
        operations = [_hex32(value, "operation_ids") for value in (operation_ids or [])]
        if not runs and not operations:
            raise ValueError("Name the removals to restore: run_ids and/or operation_ids.")
        settings = self._restore_settings()
        removals = self._removals(runs, operations)
        unknown = [value for value in operations if value not in removals]
        companions: dict[str, dict[str, Any]] = {}
        if operations and settings["recovery_restore_whole_albums"]:
            companions = self._album_companions(removals)
            removals.update(companions)
        restored = self._restored(list(removals))
        entries: list[dict[str, Any]] = []
        listed: dict[str, list[dict[str, Any]]] = {
            "already_restored": [],
            "recycle_bin": [],
            "folder_art": [],
            "refused": [],
        }
        identities: dict[str, str] = {}
        away: dict[Path, bool] = {}
        for operation_id, removal in sorted(
            removals.items(), key=lambda pair: (str(pair[1]["path"]).casefold(), pair[0])
        ):
            state = _restore_state(removal, restored)
            if (
                state["code"] == "restorable"
                and removal.get("artifact") != "companion_file"
                and (code := self._record_refusal(str(removal["path"]))) is not None
            ):
                state = {**state, "code": code, "message": _RESTORE_MESSAGES[code]}
            removal["state"] = state["code"]
            identities[operation_id] = state["identity"]
            short = {
                "operation_id": operation_id,
                "path": removal["path"],
                "run_id": removal.get("run_id"),
                "code": state["code"],
                "message": state["message"],
                "companion": operation_id in companions,
            }
            if state["code"] == "recovery_missing" and _recovery_away(removal, away):
                # 0.9.10: a drive or share that is away is no lost copy.
                short |= {"recovery_away": True, "message": _RECOVERY_AWAY}
            if state["code"] == "restorable":
                entries.append({**removal, "companion": operation_id in companions})
            elif state["code"] in listed:
                listed[state["code"]].append(short)
            else:
                listed["refused"].append(short)
        standing = (
            self.memory.standing(
                RESTORE,
                {entry["operation_id"]: identities[entry["operation_id"]] for entry in entries},
                max_age_days=self._memory_days(),
            )
            if self._skip_standing(retry_refused)
            else {}
        )
        entries = [entry for entry in entries if entry["operation_id"] not in standing]
        plan_items = [
            PlanItem(
                key=entry["operation_id"],
                units=(
                    f"folder:{str(Path(entry['path']).parent).casefold()}",
                    *(f"playlist:{path.casefold()}" for path in _removal_playlist_paths(entry)),
                    *(
                        (f"album:{entry['album_unit_id']}|{entry.get('run_id')}",)
                        if entry.get("album_unit_id")
                        else ()
                    ),
                ),
            )
            for entry in entries
        ]
        plan = plan_batches(
            plan_items,
            max_weight=int(settings["recovery_restore_batch_size"]),
            hard_max_weight=max(len(plan_items), int(settings["recovery_restore_batch_size"])),
        )
        by_id = {entry["operation_id"]: entry for entry in entries}
        batches = [[by_id[operation_id] for operation_id in batch.items] for batch in plan.batches]
        for batch in batches:
            if any(entry.get("playlist_edits") for entry in batch):
                # A shared playlist's successive exact versions must be unwound in reverse.
                batch.sort(
                    key=lambda entry: (not bool(entry.get("playlist_edits")), -entry["sequence"])
                )
        waits = self._plan_playlists(entry for batch in batches for entry in batch)
        if waits:
            # 0.9.10: a playlist that can't be opened now would lose its lines for good.
            entries, batches = [], []
        current = self._settings()
        synchronize = current.plex_sync_mode != "prepare" and (
            current.recovery_restore_plex_sync
            if synchronize_plex is None
            else bool(synchronize_plex)
        )
        authority = {
            "operation": RESTORE,
            "run_ids": sorted(runs),
            "operation_ids": sorted(entry["operation_id"] for entry in entries),
            "batches": [[entry["operation_id"] for entry in batch] for batch in batches],
            "undo_metadata_carry": bool(undo_metadata_carry),
            "synchronize_plex": synchronize,
            "settings": settings,
            # 0.9.10: only when there is one, so every other preview keeps its ID.
            **({"playlists_left": left} if (left := _playlists_left(entries)) else {}),
        }
        return {
            "runs": runs,
            "operations": operations,
            "unknown": unknown,
            "entries": entries,
            "batches": batches,
            "listed": listed,
            "standing": standing,
            "companions": companions,
            "authority": authority,
            "confirmation_id": plan_digest(authority) if entries else None,
            "synchronize_plex": synchronize,
            "settings": settings,
            "playlists_waiting": waits,
        }

    def _plan_playlists(self, entries: Iterable[dict[str, Any]]) -> tuple[PlaylistWait, ...]:
        """0.9.10: what each Undo, in this order, does to the playlists of its song: the changes
        it takes back (``playlist_edits``) and the playlists it leaves (``playlists_left``). The
        answer: the playlists that the whole restore has to wait for."""

        changed = [entry for entry in entries if entry["playlist_edits"]]
        if not changed:
            return ()
        playlists = RemovalPlaylistUndo(self._service.session_factory, simulate=True)
        if waits := playlists.waiting(
            edit for each in changed for edit in _playlists_from_document(each["playlist_edits"])
        ):
            return waits
        try:
            for entry in changed:
                undo = playlists.plan(str(entry["operation_id"]), Path(str(entry["path"])), entry)
                entry["playlist_edits"] = [edit.document() for edit in undo.edits]
                if left := undo.left_documents():
                    entry["playlists_left"] = left
        except PlaylistUndoWaits as error:
            return error.waits
        return ()

    def preview_restore(
        self,
        *,
        run_ids: Sequence[str] | None = None,
        operation_ids: Sequence[str] | None = None,
        undo_metadata_carry: bool = True,
        synchronize_plex: bool | None = None,
        retry_refused: bool = False,
    ) -> dict[str, Any]:
        """Plan the bulk restore of removal runs or single removals (read-only)."""

        plan = self._restore_plan(
            run_ids=run_ids,
            operation_ids=operation_ids,
            undo_metadata_carry=undo_metadata_carry,
            synchronize_plex=synchronize_plex,
            retry_refused=retry_refused,
        )
        entries = cast(list[dict[str, Any]], plan["entries"])
        listed = cast(dict[str, list[dict[str, Any]]], plan["listed"])
        return {
            "read_only": True,
            "confirmation_id": plan["confirmation_id"],
            "preview_id": plan["confirmation_id"],
            "run_ids": plan["runs"],
            "restorable_count": len(entries),
            "restorable": [
                {
                    "operation_id": entry["operation_id"],
                    "path": entry["path"],
                    "run_id": entry.get("run_id"),
                    "whole_album_unit_id": (
                        entry.get("album_unit_id")
                        if plan["settings"]["recovery_restore_whole_albums"]
                        else None
                    ),
                    "size_bytes": entry.get("size_bytes"),
                    "companion": entry.get("companion", False),
                    "playlist_edits": entry.get("playlist_edits", []),
                    **_left_of(entry),
                    # 0.9.10: what the kept copy of this duplicate gives back, once every copy
                    # that shares the carry is restored.
                    "kept_path": entry.get("kept_path"),
                    "gives_back_tags": bool(
                        undo_metadata_carry and entry.get("carry_operation_id")
                    ),
                    "gives_back_ratings": bool(
                        undo_metadata_carry and entry.get("user_data_carry_id")
                    ),
                }
                for entry in entries
            ],
            "album_companion_count": sum(bool(entry.get("companion")) for entry in entries),
            "batches": [
                {
                    "index": position,
                    "count": len(batch),
                    "folders": sorted({str(Path(entry["path"]).parent) for entry in batch})[:20],
                }
                for position, batch in enumerate(cast(list[list[dict[str, Any]]], plan["batches"]))
            ],
            "batch_count": len(plan["batches"]),
            "already_restored": said_unfinished(
                self._service.session_factory, listed["already_restored"]
            ),
            "already_restored_count": len(listed["already_restored"]),
            "recycle_bin": listed["recycle_bin"],
            "folder_art": listed["folder_art"],
            "refused": listed["refused"],
            "refused_count": len(listed["refused"]),
            "standing_refusals": [
                refusal.document() for refusal in cast(dict[str, Any], plan["standing"]).values()
            ],
            "standing_refusal_count": len(plan["standing"]),
            "unknown_operation_ids": plan["unknown"],
            "undo_metadata_carry": undo_metadata_carry,
            "synchronize_plex": plan["synchronize_plex"],
            "settings": plan["settings"],
            **(
                {"playlists_waiting": [each.document() for each in waits]}
                if (waits := plan["playlists_waiting"])
                else {}
            ),
            "next_step": (
                "Confirm this recovery preview for the same runs, operations and options."
                if plan["confirmation_id"]
                else f"Nothing was restored. {PlaylistUndoWaits(*waits)}"
                if waits
                else None
            ),
        }

    def execute_restore(
        self,
        *,
        confirmation_id: str,
        run_ids: Sequence[str] | None = None,
        operation_ids: Sequence[str] | None = None,
        undo_metadata_carry: bool = True,
        synchronize_plex: bool | None = None,
        retry_refused: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Restore a confirmed plan's removals batch by batch (see the module)."""

        plan = self._restore_plan(
            run_ids=run_ids,
            operation_ids=operation_ids,
            undo_metadata_carry=undo_metadata_carry,
            synchronize_plex=synchronize_plex,
            retry_refused=retry_refused,
        )
        if plan["playlists_waiting"]:
            raise PlaylistUndoWaits(*plan["playlists_waiting"])
        if plan["confirmation_id"] is None:
            raise ValueError("Nothing to restore; no file changed.")
        if plan["confirmation_id"] != confirmation_id:
            raise ValueError(
                "The removals, their recovery copies or the restore settings changed since the "
                "preview; nothing was restored. Preview again."
            )
        started = time.monotonic()
        # 0.9.10: every restore of this run names it, so the run can be undone as one.
        restore_run_id = uuid4().hex
        context = restore_run_context(restore_run_id)
        # 0.9.10: each restore also names what it takes back from its kept copy, in case it breaks
        # off before that.
        promised = self._carries_to_take_back(plan) if undo_metadata_carry else frozenset()
        batches = cast(list[list[dict[str, Any]]], plan["batches"])
        total = sum(len(batch) for batch in batches)
        report = BatchFailures(self._settings(), total, "restore")
        prior = set(report.previous.get("failed_restores", ()))
        done = 0
        playlists = RemovalPlaylistUndo(
            self._service.session_factory,
            leave=(
                Path(left["path"])
                for batch in batches
                for entry in batch
                for left in entry.get("playlists_left", ())
                if left["code"] == "playlist_changed"
            ),
        )
        restored: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        refusals: list[Refusal] = []
        cleared: list[str] = []
        outcomes = _Outcomes()
        for position, batch in enumerate(batches):
            if _cancelled(is_cancelled):
                outcomes.stop_reason = "cancelled"
                break
            batch_restored = batch_failed = 0
            for entry in batch:
                if _cancelled(is_cancelled):
                    outcomes.stop_reason = "cancelled"
                    break
                operation_id = str(entry["operation_id"])
                if operation_id in prior:
                    report.record(skipped=True)
                    done += 1
                    continue
                try:
                    result = self._service.restore_duplicate(
                        operation_id,
                        playlists=playlists,
                        _context=context
                        | takes_back(each for each in _carries(entry) if each in promised),
                        _plex_run=restore_run_id,
                    )
                except Exception as exc:
                    # The next song's playlists are planned from what is really there.
                    playlists = playlists.replanned()
                    message = plain_failure(exc)
                    waits = exc.waits if isinstance(exc, PlaylistUndoWaits) else ()
                    code = waits[0].code if waits else _restore_failure_code(message)
                    failed.append(
                        {
                            "operation_id": operation_id,
                            "path": entry["path"],
                            "code": code,
                            "message": message,
                            **(
                                {"playlists_waiting": [each.document() for each in waits]}
                                if waits
                                else {}
                            ),
                            # 0.9.10: its bytes are there all the same: its record or its
                            # playlists broke off after it. Nobody may say that nothing was
                            # written, or that another program's file may be the restored one.
                            **(
                                {"recovery_required": True}
                                if isinstance(exc, RestoreUnfinishedError)
                                or code == "playlist_unfinished"
                                else {}
                            ),
                        }
                    )
                    # 0.9.10: a file in use or a drive that is away passes: asked again next time.
                    if not waits and not availability.unavailable(exc):
                        refusals.append(
                            Refusal(
                                item=operation_id,
                                code=code,
                                identity=_restore_state(entry, set())["identity"],
                                message=message,
                            )
                        )
                    batch_failed += 1
                    prior.add(operation_id)
                    report.record(failed[-1] if failed[-1].get("recovery_required") else exc)
                else:
                    report.record()
                    restored.append(
                        {
                            "operation_id": operation_id,
                            "path": entry["path"],
                            "restore_operation_id": result.get("operation_id"),
                            **restore_notice(result),
                            **(
                                {"restored_playlist_paths": result["restored_playlist_paths"]}
                                if result.get("restored_playlist_paths")
                                else {}
                            ),
                            **_left_of(result),
                            "run_id": entry.get("run_id"),
                            **(
                                {"artifact": "companion_file"}
                                if entry.get("artifact") == "companion_file"
                                else {}
                            ),
                        }
                    )
                    cleared.append(operation_id)
                    batch_restored += 1
                done += 1
                if progress is not None:
                    progress(done, total, str(entry["path"]))
                if report.reason:
                    outcomes.stop_reason = report.reason
                    break
            status = "completed" if not batch_failed else "failed"
            outcomes.add(
                {
                    "index": position,
                    "count": len(batch),
                    "restored": batch_restored,
                    "failed": batch_failed,
                    "status": status,
                }
            )
            if outcomes.stop_reason:
                break
            if batch_failed and report.policy == "stop":
                outcomes.stop_reason = "batch_failed"
                break
        for position in range(len(outcomes.batches), len(batches)):
            outcomes.add({"index": position, "count": len(batches[position]), "status": "not_run"})
        if refusals or cleared:
            self.memory.record(RESTORE, refusals, cleared=cleared, max_age_days=self._memory_days())
        # 0.7.98 part A: the user-data carries first (Plex, frames-only writes).
        undo_metadata_carry = undo_metadata_carry and not report.reason
        user_data_undo = (
            self._undo_user_data(plan, restored, restore_run_id) if undo_metadata_carry else []
        )
        carry_undo = (
            self._undo_carries(plan, restored, restore_run_id) if undo_metadata_carry else []
        )
        plex_sync: dict[str, Any] | None = None
        plex_rescan: dict[str, Any] | None = None
        restored_paths = [
            str(item["path"])
            for item in restored
            if item.get("artifact") != "companion_file" and os.path.exists(str(item["path"]))
        ]
        if (
            plan["synchronize_plex"]
            and not report.reason
            and restored_paths
            and self._settings().plex_enabled
            and not _cancelled(is_cancelled)
        ):
            settings = self._settings()
            # 0.7.86: the restored copies' folders once, then Plex is verified to list them;
            # the paced resync then finds them indexed.
            plex_rescan = self._service._plex_folder_rescan().run(
                [Path(path) for path in restored_paths],
                kind="restored",
                origin="library.recovery.restore.execute",
                is_cancelled=is_cancelled,
            )
            try:
                plex_sync = self._service._plex_check().resync_paths(
                    restored_paths,
                    fields=None,
                    batch_size=settings.plex_check_resync_batch_size,
                    pause_seconds=settings.plex_check_resync_pause_seconds,
                    verify=False,
                    is_cancelled=is_cancelled,
                )
            except Exception as exc:  # the restores stand; only their Plex sync did not run
                plex_sync = {
                    "status": "failed",
                    "message": str(exc) or type(exc).__name__,
                    "retry": {
                        "operation": "plex.check.resync.preview",
                        "arguments": {"paths": restored_paths[:1_000]},
                    },
                }
        # 0.9.10: then their own stars, plays and playlist places; Plex has read the folders.
        in_plex = (
            {}
            if report.reason or (plex_sync or {}).get("stop_reason")
            else self._service._restored_songs().finish(
                restore_run_id,
                restored_paths,
                origin="library.recovery.restore.execute",
                told=not plan["synchronize_plex"]
                or (plex_rescan or {}).get("status", "unavailable")
                not in {"failed", "unavailable"},
                patient=False,
                is_cancelled=is_cancelled,
            )
        )
        return {
            **report.document(
                outcomes.status() if restored or failed else "failed", outcomes.stop_reason
            ),
            **({"failed_restores": sorted(prior)} if report.reason == "failure_threshold" else {}),
            "restored": restored,
            "restored_count": len(restored),
            "failed": failed,
            "failed_count": len(failed),
            "batches": outcomes.batches,
            "batch_count": len(batches),
            "metadata_carry_undo": carry_undo,
            "user_data_carry_undo": user_data_undo,
            "plex_sync": plex_sync,
            "plex_rescan": plex_rescan,
            **in_plex,
            "recycle_bin": cast(dict[str, Any], plan["listed"])["recycle_bin"],
            "restore_run_id": restore_run_id,
            "undo": restore_undo_document(restore_run_id, bool(restored)),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def _carries_to_take_back(self, plan: Mapping[str, Any]) -> frozenset[str]:
        """0.9.10: the carries whose every removal this plan reverses, or an earlier restore did.
        Only those are taken back."""

        entries = cast(list[dict[str, Any]], plan["entries"])
        coming = {str(entry["operation_id"]) for entry in entries}
        carries = list(dict.fromkeys(each for entry in entries for each in _carries(entry)))
        removals = [
            removal
            for name in ("duplicate_user_data_carry_id", "duplicate_carry_operation_id")
            for removal in self._removals_of_carries(name, carries)
        ]
        away = {operation_id for operation_id, _carry in removals} - coming
        away -= self._restored(list(away))
        return frozenset(carries) - {
            carry for operation_id, carry in removals if operation_id in away
        }

    def _removals_of_carries(self, name: str, carry_ids: Sequence[str]) -> list[tuple[str, str]]:
        """Each completed removal that names one of these carries, with the carry."""

        if not carry_ids:
            return []
        model = DuplicateRecoveryEventModel
        named = payload_path(f"$.details.{name}")
        with self._service.session_factory() as session:
            return [
                (str(operation_id), str(carry))
                for operation_id, carry in session.execute(
                    select(model.operation_id, named).where(
                        model.transaction_kind.in_(("duplicate_remove", "library_delete")),
                        model.event_type == "COMPLETED",
                        named.in_(carry_ids),
                    )
                )
            ]

    def _undo_user_data(
        self,
        plan: Mapping[str, Any],
        restored: Sequence[Mapping[str, Any]],
        restore_run_id: str,
    ) -> list[dict[str, Any]]:
        """0.7.98 part A: undo each user-data carry whose removed copies are all
        back now (a carry gives one retained copy the data of every copy removed for it)."""

        back_now = {str(item["operation_id"]) for item in restored}
        carry_ids = list(
            dict.fromkeys(
                str(entry["user_data_carry_id"])
                for entry in cast(list[dict[str, Any]], plan["entries"])
                if entry.get("user_data_carry_id") and entry["operation_id"] in back_now
            )
        )
        if not carry_ids:
            return []
        removals = self._removals_of_carries("duplicate_user_data_carry_id", carry_ids)
        back = self._restored([operation_id for operation_id, _carry in removals])
        ready: list[str] = []
        results: list[dict[str, Any]] = []
        for carry_id in carry_ids:
            members = [operation_id for operation_id, carry in removals if carry == carry_id]
            if members and all(member in back for member in members):
                ready.append(carry_id)
            else:
                results.append(
                    {
                        "carry_id": carry_id,
                        "result": "kept",
                        "message": "Other copies this carry was made for are still removed.",
                    }
                )
        if ready:
            from beatneat.automation.duplicate_user_data_operations import (
                DuplicateUserDataOperations,
            )

            results.extend(
                DuplicateUserDataOperations(self._service).undo_entries(
                    ready, restore_run_id=restore_run_id
                )
            )
        return results

    def _undo_carries(
        self,
        plan: Mapping[str, Any],
        restored: Sequence[Mapping[str, Any]],
        restore_run_id: str,
    ) -> list[dict[str, Any]]:
        """Undo each metadata carry whose removed copies are all back now."""

        carry_ids = list(
            dict.fromkeys(
                str(entry["carry_operation_id"])
                for entry in cast(list[dict[str, Any]], plan["entries"])
                if entry.get("carry_operation_id")
                and entry["operation_id"] in {str(item["operation_id"]) for item in restored}
            )
        )
        if not carry_ids:
            return []
        removals = self._removals_of_carries("duplicate_carry_operation_id", carry_ids)
        back = self._restored([operation_id for operation_id, _carry in removals])
        results: list[dict[str, Any]] = []
        operations = self._service._duplicate_copies()
        for carry_id in carry_ids:
            members = [operation_id for operation_id, carry in removals if carry == carry_id]
            if members and all(member in back for member in members):
                results.append(
                    operations._undo_carry(
                        carry_id, undo_operation_id=carry_undo_id(restore_run_id, carry_id)
                    )
                )
            else:
                results.append(
                    {
                        "operation_id": carry_id,
                        "status": "kept",
                        "message": "Other copies this carry was written for are still removed.",
                    }
                )
        return results


# 0.7.94 (part A, F9): the parts of a Full Auto batch's ``timing`` block a planned run and a
# tranche receipt keep (the phase times of application/phase_timing and the older totals).
_BATCH_TIMING_KEYS: Final = (
    "total_seconds",
    "preparation_seconds",
    "preparation_wait_seconds",
    "decision_and_apply_seconds",
    "plex_seconds",
    "plex_post_apply_seconds",
    # 0.7.96 part C (P3-9): each batch's Plex sub-phases, kept in the run's and
    # the tranche's timing so the tail's parts stay measurable.
    "plex_delayed_recheck_seconds",
    "plex_settle_wait_seconds",
    "plex_scan_wait_seconds",
    "plex_artist_wait_seconds",
    "plex_lanes_seconds",
    "plex_repair_first_wait_seconds",
    "plex_path_stable_wave_wait_seconds",
    # 0.7.97 part B (P3-9): every caller's limiter waits during the batch; the
    # batch's own waits are the provider_wait phase.
    "provider_wait_all_callers_seconds",
    *(f"{name}_seconds" for name in phase_timing.PHASES),
    *phase_timing.COUNTERS,
    "sqlite_seconds",
    "sqlite_statements",
)


class _OverlappedBatch:
    """0.7.94 (part A, F2): one batch of an overlapped planned run (``_run_overlapped``)."""

    def __init__(
        self,
        position: int,
        batch: BoundBatch,
        identities: dict[str, str],
        tail_slot: threading.Lock,
    ) -> None:
        self.position = position
        self.batch = batch
        self.identities = identities
        self._tail_slot = tail_slot
        self.writes_done = threading.Event()
        self.snapshot: dict[str, Any] | None = None
        self.future: Future[dict[str, Any]]
        self.overlapped_with: int | None = None
        self._writes_done_at: float | None = None
        self._finished_at: float | None = None
        self._holds_slot = False

    def _hook(self, snapshot: dict[str, Any]) -> None:
        if self.writes_done.is_set():
            return  # a nested Full Auto of the same batch (a conversion's Library tracks)
        self.snapshot = snapshot
        self._writes_done_at = time.monotonic()
        self.writes_done.set()
        self._tail_slot.acquire()
        self._holds_slot = True

    def start(self, executor: ThreadPoolExecutor, run: Callable[[], dict[str, Any]]) -> None:
        from beatneat.automation import service as service_module

        def body() -> dict[str, Any]:
            token = service_module._WRITES_DONE_HOOK.set(self._hook)
            try:
                return run()
            finally:
                service_module._WRITES_DONE_HOOK.reset(token)
                self._finished_at = time.monotonic()
                self.writes_done.set()
                if self._holds_slot:
                    self._holds_slot = False
                    self._tail_slot.release()

        self.future = executor.submit(phase_timing.bound(body))

    def wait_for_writes(self) -> None:
        while not self.writes_done.wait(0.5):
            if self.future.done():
                return

    def may_overlap(self, following: BoundBatch) -> bool:
        """Whether ``following`` may write while this batch's Plex tail runs."""

        if self.future.done():
            return True
        snapshot = self.snapshot
        if snapshot is None:
            return False
        if (
            snapshot.get("cancelled")
            or snapshot.get("stop_reason")
            or snapshot.get("recovery_capacity_required")
        ):
            return False
        roots = [str(folder) for folder in snapshot.get("folders") or []]
        for path in following.paths:
            folder = os.path.normcase(str(Path(path).absolute().parent))
            for root in roots:
                if folder == root or _under(folder, root) or _under(root, folder):
                    return False
        return True

    def tail_document(self) -> dict[str, Any] | None:
        if self._writes_done_at is None:
            return None
        finished = self._finished_at or time.monotonic()
        document: dict[str, Any] = {
            "mode": "overlap_next_batch",
            "tail_seconds": round(max(0.0, finished - self._writes_done_at), 3),
        }
        if self.overlapped_with is not None:
            document["overlapped_with_batch"] = self.overlapped_with
        return document


def _under(path: str, root: str) -> bool:
    prefix = root.rstrip("\\/") + os.sep
    return path.startswith(prefix)


def batch_timing_document(result: Mapping[str, Any], *, track_count: int) -> dict[str, Any]:
    """0.7.94 (part A, F9): one Full Auto batch's timing as a planned run keeps it."""

    timing = result.get("timing")
    if not isinstance(timing, Mapping):
        return {}
    document: dict[str, Any] = {
        key: timing[key]
        for key in _BATCH_TIMING_KEYS
        if isinstance(timing.get(key), int | float) and not isinstance(timing.get(key), bool)
    }
    document["track_count"] = int(track_count)
    usage = timing.get("recovery_usage")
    if isinstance(usage, list) and usage and isinstance(usage[0], Mapping):
        # What the capacity checks knew of the recovery folder when the batch ended.
        document["recovery_usage"] = {
            key: usage[0].get(key)
            for key in ("age_seconds", "walk_seconds", "walk_in_flight", "file_count")
        }
    return document


# 0.7.97 part B (P3-9): the parts of each batch's timing kept per batch (the Plex
# sub-phases, the provider waits and the discoveries), so a run's sum does not hide which batch
# spent them.
BATCH_DETAIL_KEYS: Final = (
    "track_count",
    "total_seconds",
    "plex_seconds",
    "plex_post_apply_seconds",
    "plex_delayed_recheck_seconds",
    "plex_settle_wait_seconds",
    "plex_scan_wait_seconds",
    "plex_artist_wait_seconds",
    "plex_lanes_seconds",
    "plex_repair_first_wait_seconds",
    "plex_path_stable_wave_wait_seconds",
    "plex_inline_seconds",
    "plex_tail_seconds",
    "provider_wait_seconds",
    "provider_wait_all_callers_seconds",
    "artwork_discovery_seconds",
    "artwork_fetch_seconds",
    "preview_downloads",
)


def batch_details(timings: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """0.7.97 part B (P3-9): each batch's Plex sub-phases and provider waits."""

    return [
        {"batch": position, **{key: item[key] for key in BATCH_DETAIL_KEYS if key in item}}
        for position, item in enumerate(timings, start=1)
    ]


def run_timing_document(timings: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """0.7.94 (part A, F9): batch timings summed, with the mean seconds per track; 0.7.97 part B
    (P3-9): and each batch's Plex sub-phases and provider waits (``batches``)."""

    if not timings:
        return None
    total = phase_timing.summed(
        [{key: value for key, value in item.items() if key != "recovery_usage"} for item in timings]
    )
    total.pop("sqlite_busy_wait_seconds", None)
    tracks = int(total.get("track_count") or 0)
    return {
        "batch_count": len(timings),
        **total,
        "per_track": phase_timing.per_track(total, tracks),
        "batches": batch_details(timings),
    }


def _with_run_rechecks(
    timing: dict[str, Any] | None, rechecks: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """0.7.96 part C: a run's timing with its run-level delayed Plex re-check
    (``tranche_plex_rechecks`` ``per_run``) counted in its Plex tail."""

    if timing is None or not rechecks:
        return timing
    seconds = float(rechecks.get("seconds") or 0.0)
    document = dict(timing)
    document["plex_run_delayed_recheck_seconds"] = round(seconds, 3)
    for key in ("plex_seconds", "plex_tail_seconds", "plex_post_apply_seconds"):
        if isinstance(document.get(key), int | float):
            document[key] = round(float(document[key]) + seconds, 3)
    tracks = int(document.get("track_count") or 0)
    document["per_track"] = phase_timing.per_track(
        {key: value for key, value in document.items() if key not in {"per_track", "batches"}},
        tracks,
    )
    return document


def _plex_tracker() -> Any:
    from beatneat.application.plex_health import TRACKER

    return TRACKER


def _refusal_status(error: ValueError) -> str:
    """A batch execute's refusal: its preview no longer matches (``batch_changed``), or another
    refusal (``batch_refused``: recovery capacity, a refused setting ...)."""

    text_value = str(error).casefold()
    if (
        "changed since" in text_value
        or "does not match" in text_value
        or "nothing to remove" in text_value
        or says_not_in_library(str(error))
    ):
        return "batch_changed"
    return "batch_refused"


def _payload_details(payload: object) -> dict[str, Any]:
    import json

    try:
        document = json.loads(str(payload))
    except (TypeError, ValueError):
        return {}
    details = document.get("details") if isinstance(document, dict) else None
    return details if isinstance(details, dict) else {}


def _removal(
    places: MovedPlaces, operation_id: str, sequence: int, payload: object, removed_at: datetime
) -> dict[str, Any]:
    details, left = removal_as_moved(places, _payload_details(payload), removed_at)
    return {
        **({"playlists_left": left} if left else {}),
        "operation_id": operation_id,
        "sequence": sequence,
        "path": str(details.get("path") or ""),
        "destination": details.get("destination"),
        "recovery_path": details.get("recovery_path"),
        "recovery_root": details.get("recovery_root"),
        "size_bytes": details.get("size_bytes"),
        "artifact": details.get("artifact"),
        "run_id": details.get("duplicate_run_id") or details.get("library_delete_run_id"),
        "batch_run_id": details.get("duplicate_batch_run_id"),
        "delete_run_id": details.get("library_delete_run_id"),
        "album_unit_id": details.get("duplicate_album_unit_id"),
        "carry_operation_id": details.get("duplicate_carry_operation_id"),
        # 0.7.98 part A: the user-data carry this removal's copy gave its data to.
        "user_data_carry_id": details.get("duplicate_user_data_carry_id"),
        "kept_path": details.get("duplicate_kept_path"),
        "playlist_edits": details.get("playlist_edits", []),
        "playlist_successor": details.get("playlist_successor"),
    }


def _left_of(result: Mapping[str, Any]) -> dict[str, Any]:
    """0.9.10: the playlists that a restore leaves as they are, when there are any."""

    left = result.get("playlists_left")
    return {"playlists_left": left} if left else {}


def _playlists_left(entries: Iterable[Mapping[str, Any]]) -> list[list[Any]]:
    return sorted(
        [entry["operation_id"], entry["playlists_left"]]
        for entry in entries
        if entry.get("playlists_left")
    )


def _removal_playlist_paths(entry: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(edit["original"]["identity"]["path"] for edit in entry.get("playlist_edits", ()))


_RESTORE_MESSAGES: Final[Mapping[str, str]] = {
    "restorable": "The managed-recovery copy is present and the original path is free.",
    "already_restored": "Already restored (a journaled restore of this removal exists).",
    "recycle_bin": "Moved to the Windows Recycle Bin; restore it from there.",
    "folder_art": "Folder artwork moved to recovery. Use Restore folder artwork to undo it.",
    "target_occupied": "A file is at the original path now; the restore would not overwrite it.",
    "recovery_missing": "The managed-recovery copy is missing.",
    "recovery_changed": "The managed-recovery copy no longer has its recorded size.",
    "no_receipt": "The removal predates durable restore receipts.",
    "no_inventory_record": "Another song has taken over this file's Library record, so BeatNeat "
    "can't bring the file back. Copy it from your backup, then scan its folder.",
    "path_held_by_another_record": "The Library still lists another song at the original path. "
    "Scan its folder first.",
}


_RECOVERY_AWAY: Final = "The recovery folder can't be reached now."


def _carries(entry: Mapping[str, Any]) -> list[str]:
    """What this removal's kept copy received for it: the rating carry and the tag write."""

    names = (entry.get("user_data_carry_id"), entry.get("carry_operation_id"))
    return [str(name) for name in names if name]


def _recovery_away(removal: Mapping[str, Any], known: dict[Path, bool]) -> bool:
    """0.9.10: whether the recovery folder that this removal used is away, whatever folder the
    settings name now. Each folder is asked once."""

    copy = Path(str(removal["recovery_path"]))
    named = removal.get("recovery_root")
    # The copy lies in <recovery folder>/<kind of removal>/<operation>/.
    root = Path(str(named)) if named else copy.parents[min(2, len(copy.parents) - 1)]
    if root not in known:
        known[root] = not managed_path(root).is_dir()
    return known[root]


def _stat_identity(path: str | None) -> list[Any]:
    if not path:
        return [None]
    try:
        info = os.stat(path)
    except OSError:
        return ["missing"]
    return [info.st_size, info.st_mtime_ns]


def _restore_state(removal: Mapping[str, Any], restored: set[str]) -> dict[str, Any]:
    operation_id = str(removal["operation_id"])
    path = str(removal.get("path") or "")
    recovery = removal.get("recovery_path")
    identity = state_identity(_stat_identity(path), _stat_identity(cast(str | None, recovery)))
    if operation_id in restored:
        code = "already_restored"
    elif removal.get("artifact") == "folder_art":
        code = "folder_art"
    elif (
        removal.get("destination") != "managed_recovery"
        and removal.get("artifact") != "companion_file"
    ):
        code = "recycle_bin"
    elif not path or not recovery:
        code = "no_receipt"
    elif os.path.exists(path):
        code = "target_occupied"
    elif not os.path.exists(str(recovery)):
        code = "recovery_missing"
    elif removal.get("size_bytes") is not None and os.path.getsize(str(recovery)) != int(
        removal["size_bytes"]
    ):
        code = "recovery_changed"
    else:
        code = "restorable"
    return {"code": code, "message": _RESTORE_MESSAGES[code], "identity": identity}


def _restore_failure_code(message: str) -> str:
    text_value = message.casefold()
    if "occupied" in text_value:
        return "target_occupied"
    if "no longer matches" in text_value:
        return "recovery_changed"
    if "another library record" in text_value:
        return "path_held_by_another_record"
    if "no retained inventory record" in text_value:
        return "no_inventory_record"
    return "restore_failed"
