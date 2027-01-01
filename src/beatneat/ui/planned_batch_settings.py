"""Settings > Library: tool-planned batches.

``library.full_auto.batches.*``, ``library.duplicates.remove.batches.*`` and
``library.recovery.restore.*`` take any number of files and plan their own batches, never
splitting an album or one recording's copies (``automation/batched_operations.py``). These rows
size the batches, decide whether items refused for the same reason as last time are skipped, and
whether a failed batch stops the run, what a duplicates plan does with a component larger than
one batch (``duplicates_batch_oversized``) and with a group whose albums land in different
batches (``duplicates_batch_split_groups``). The rows sit below the Library > Duplicates rows; each
row's info button and search text come from its settings-reference row and its informational
(``ui/setting_details/planned_batches.py``).
"""

from __future__ import annotations

from typing import cast

from PySide6.QtWidgets import QComboBox, QSpinBox

from beatneat.ui import messages_write_safety as safety
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors
from beatneat.ui.wrapping_check_box import WrappingCheckBox

FULL_AUTO_ROW = "Full Auto batch"
GROUPS_ROW = "Duplicates batch groups"
FILES_ROW = "Duplicates batch files"
OVERSIZED_ROW = "Duplicates: larger than a batch"
SPLIT_GROUPS_ROW = "Duplicates: groups across batches"
RESTORE_ROW = "Restore batch"
WHOLE_ALBUMS_ROW = "Restore whole albums"
RESTORE_PLEX_ROW = "Restore: Plex re-sync"
STANDING_ROW = "Skip standing refusals"
MEMORY_ROW = "Refusal memory"
FAILURE_ROW = "Failed batch"


class PlannedBatchSettingsGroup(ScalarSettingsEditors):
    """Batch sizes, split decisions, and failure and restore preferences."""

    rows = (
        ScalarSettingRow(
            "full_auto_batch_size",
            FULL_AUTO_ROW,
            "fullAutoBatchSizeSpinBox",
            "Tracks per planned Full Auto batch",
            "number",
            minimum=1,
            maximum=256,
            suffix=" tracks",
            terms=("planned batch", "batch size", "tranche"),
            tooltip=(
                "A planned Full Auto run (library.full_auto.batches) writes this many tracks per "
                "batch. An album, and the copies of one recording, are never split: an album of "
                "up to 256 tracks gets a batch of its own, a larger one is refused. Default 128 "
                "(the tranche size)."
            ),
        ),
        ScalarSettingRow(
            "duplicates_batch_max_groups",
            GROUPS_ROW,
            "duplicatesBatchMaxGroupsSpinBox",
            "Duplicate groups per planned removal batch",
            "number",
            minimum=1,
            maximum=256,
            suffix=" groups",
            terms=("planned batch", "duplicates batch"),
            tooltip=(
                "A planned duplicates removal (library.duplicates.remove.batches) puts at most "
                "this many duplicate groups in one batch; a whole album's groups stay together. "
                "Default 256."
            ),
        ),
        ScalarSettingRow(
            "duplicates_batch_max_files",
            FILES_ROW,
            "duplicatesBatchMaxFilesSpinBox",
            "Files per planned duplicates removal batch",
            "number",
            minimum=2,
            maximum=1_024,
            suffix=" files",
            terms=("planned batch", "duplicates batch"),
            tooltip=(
                "... and at most this many files, the albums' other tracks included (an album is "
                "never split). Default 1,024."
            ),
        ),
        ScalarSettingRow(
            "duplicates_batch_oversized",
            OVERSIZED_ROW,
            "duplicatesBatchOversizedComboBox",
            "What a planned duplicates removal does with a component larger than one batch",
            "choice",
            (
                ("Split it along whole albums · Recommended", "split_by_album"),
                ("Leave it out (report it as oversized)", "refuse"),
            ),
            terms=("oversized", "component too large", "split component"),
            tooltip=(
                "When the named files' albums and duplicate groups form one component larger "
                "than one batch (1,024 files, 256 groups; mixed folders and chart collections "
                "link many albums), it is split along its whole albums into batches of its own: "
                "no album is ever split, one album's copies stay together. Leave it out: the "
                "component is listed as oversized and not planned. Either way the preview's "
                "summary reports it with its counts."
            ),
        ),
        ScalarSettingRow(
            "duplicates_batch_split_groups",
            SPLIT_GROUPS_ROW,
            "duplicatesBatchSplitGroupsComboBox",
            "What happens to a duplicate group whose albums land in different batches",
            "choice",
            (
                ("Refuse it and hold its files · Recommended", "refuse"),
                ("Let each batch decide the copies it holds", "plan_parts"),
            ),
            terms=("group spans batches", "plan parts", "held files"),
            tooltip=(
                "When one group spans different batches, either hold all files in the "
                "group and keep their albums whole, or let each batch rank only the files "
                "it holds. A copy can be removed only for one kept in the same batch."
            ),
        ),
        ScalarSettingRow(
            "recovery_restore_batch_size",
            RESTORE_ROW,
            "recoveryRestoreBatchSizeSpinBox",
            "Removals per bulk restore batch",
            "number",
            minimum=1,
            maximum=1_000,
            suffix=" files",
            terms=("restore", "recovery folder", "managed recovery", "bulk restore"),
            tooltip=(
                "A bulk restore (library.recovery.restore) of a removal run restores whole "
                "folders per batch, up to this many files (a larger folder is a batch of its "
                "own). Default 256."
            ),
        ),
        ScalarSettingRow(
            "recovery_restore_whole_albums",
            WHOLE_ALBUMS_ROW,
            "recoveryRestoreWholeAlbumsCheckBox",
            "A restore of single removals takes the album's other removals of the run too",
            "switch",
            text="Restoring one copy of an album restores the whole album",
            terms=("restore", "whole album"),
            tooltip=(
                "On by default. When a restore selects individual removals, restore the "
                "other removals of the same album in that run too. Turn this off to "
                "restore just the selected copies."
            ),
        ),
        ScalarSettingRow(
            "recovery_restore_plex_sync",
            RESTORE_PLEX_ROW,
            "recoveryRestorePlexSyncCheckBox",
            "A bulk restore re-synchronizes Plex by default",
            "switch",
            text="Re-synchronize the restored files with Plex",
            terms=("restore", "plex re-sync"),
            tooltip=(
                "On by default. After a bulk restore, sync the restored files to Plex in "
                "paced batches using the Plex resync settings. A restore can override "
                "this choice."
            ),
        ),
        ScalarSettingRow(
            "batch_skip_standing_refusals",
            STANDING_ROW,
            "batchSkipStandingRefusalsCheckBox",
            "A planned run skips items refused for the same reason last time while unchanged",
            "switch",
            text="Skip items refused for the same reason last time",
            terms=("standing refusal", "planned batch", "retry refused"),
            tooltip=(
                "An item a planned run refused (a write the writer refuses, a duplicate group "
                "without enough proof, an occupied restore target) is remembered; while it is "
                "unchanged the next plan skips it instead of filling its batch again, and lists "
                "it as a standing refusal. A request's retry_refused takes such items in once. "
                "Default on."
            ),
        ),
        ScalarSettingRow(
            "batch_refusal_memory_days",
            MEMORY_ROW,
            "batchRefusalMemoryDaysSpinBox",
            "Days a planned run's refusal is remembered",
            "number",
            minimum=1,
            maximum=365,
            suffix=" days",
            terms=("standing refusal", "refusal memory"),
            tooltip="How long a refusal is remembered after it was last seen. Default 30 days.",
        ),
        ScalarSettingRow(
            "batch_failure_policy",
            FAILURE_ROW,
            "batchFailurePolicyComboBox",
            safety.WRITES_BATCH.text,
            "choice",
            tuple((msg.text, key) for key, msg in safety.BATCH_CHOICES.items()),
            terms=(
                "planned batch",
                "failed batch",
                "batch failures",
                "skip",
                "stop",
                "pause",
                "threshold",
            ),
            tooltip=safety.FILE_SAFETY.text,
        ),
        ScalarSettingRow(
            "batch_failure_limit",
            safety.FILE_LIMIT.text,
            "batchFailureLimitSpinBox",
            safety.FILE_LIMIT.text,
            "number",
            minimum=1,
            maximum=10_000,
            terms=("failed batch", "batch failures", "pause", "threshold"),
            tooltip=safety.FILE_RULE.text,
        ),
    )

    @property
    def full_auto(self) -> QSpinBox:
        return cast(QSpinBox, self.controls["full_auto_batch_size"])

    @property
    def groups(self) -> QSpinBox:
        return cast(QSpinBox, self.controls["duplicates_batch_max_groups"])

    @property
    def files(self) -> QSpinBox:
        return cast(QSpinBox, self.controls["duplicates_batch_max_files"])

    @property
    def oversized(self) -> QComboBox:
        return cast(QComboBox, self.controls["duplicates_batch_oversized"])

    @property
    def split_groups(self) -> QComboBox:
        return cast(QComboBox, self.controls["duplicates_batch_split_groups"])

    @property
    def restore(self) -> QSpinBox:
        return cast(QSpinBox, self.controls["recovery_restore_batch_size"])

    @property
    def whole_albums(self) -> WrappingCheckBox:
        return cast(WrappingCheckBox, self.controls["recovery_restore_whole_albums"])

    @property
    def restore_plex(self) -> WrappingCheckBox:
        return cast(WrappingCheckBox, self.controls["recovery_restore_plex_sync"])

    @property
    def standing(self) -> WrappingCheckBox:
        return cast(WrappingCheckBox, self.controls["batch_skip_standing_refusals"])

    @property
    def memory_days(self) -> QSpinBox:
        return cast(QSpinBox, self.controls["batch_refusal_memory_days"])

    @property
    def failure(self) -> QComboBox:
        return cast(QComboBox, self.controls["batch_failure_policy"])
