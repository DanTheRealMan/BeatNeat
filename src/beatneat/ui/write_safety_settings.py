"""Settings rows for write safety, credits repairs and reviewer values.

Settings > Safety > Rehearse tag writes: whether a single Apply, Full Auto, and the repair and
unification previews rehearse each MP3/MP2 tag write in memory (the writer's own frame changes,
save and checks), so a write the staged copy would refuse is refused in the preview instead of at
execute.

Settings > Safety > Isolate a refused class: whether a batch write that is refused for an exact
value leaves out every other file whose plan writes that value with it, so one refused class costs
one isolation round.

Settings > Safety > Restore joined genres and Restore ID3v1 comments: whether a credits repair
restores, exactly, the genres an earlier ID3v2.3 save joined with "/" and the ID3v1 trailer
comment an earlier save emptied.

Settings > Safety > Restore the comment with a copied frame: whether removing a
``COMM:ID3v1 Comment:eng`` frame an earlier write copied from the ID3v1 trailer also writes the
trailer's comment back when an earlier save emptied it (the frame is then the file's only copy).

Settings > Library > Approve values without research: whether ``review.approve_values`` on a
track that was never identified records a minimal manual identification run instead of refusing.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QComboBox, QFormLayout, QLineEdit

from beatneat.config import UserSettings
from beatneat.domain.tag_editor import MAX_CUSTOM_FIELDS
from beatneat.ui import messages_write_safety as safety
from beatneat.ui import review_messages as words
from beatneat.ui.settings_captions import field_caption
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors
from beatneat.ui.wrapping_check_box import WrappingCheckBox

# 0.8.58: the most tracks one tag edit may preview; None is Unlimited. Above 256 the edit
# is previewed and written in chunks with Pause, Continue and Cancel, one confirmation and one
# Undo.
TAG_EDITOR_BATCH_CHOICES: tuple[tuple[str, int | None], ...] = (
    ("50 tracks · Recommended", 50),
    ("100 tracks", 100),
    ("256 tracks · one batch", 256),
    ("500 tracks", 500),
    ("1,000 tracks", 1_000),
    ("Unlimited", None),
)
_WRITE_REPAIR_CHOICES = (
    ("Repair, then write · Recommended", "repair"),
    ("Write tags without repairing", "write_as_is"),
    ("Skip the file", "skip"),
)


class FileWritePolicySettingsGroup(ScalarSettingsEditors):
    """Recovery-copy, damaged-source and Apply confirmation preferences."""

    rows = (
        ScalarSettingRow(
            "backup_strategy",
            "Backup strategy",
            "backupStrategyComboBox",
            "",
            "choice",
            (
                ("Full file backup · Recommended", "full_file"),
                (words.SETTINGS_CHOICE_BACKUP_STRATEGY_DATABASE_HISTORY.text, "database_history"),
            ),
            tooltip=words.SETTINGS_UNDO_CHOICE.text,
        ),
        ScalarSettingRow(
            "external_edit_response",
            safety.EDIT_LABEL.text,
            "externalEditResponseComboBox",
            safety.EDIT_LABEL.text,
            "choice",
            tuple((label.text, key) for key, label in safety.EDIT_CHOICES.items()),
            terms=("externally modified file", "files that changed by themselves", "rescan"),
        ),
        # 0.8.61: what Review's Apply does with an approved file whose audit found damage.
        ScalarSettingRow(
            "approved_damage_handling",
            "When an approved file is damaged",
            "approvedDamageHandlingComboBox",
            "What Apply does with an approved file the integrity check found damaged",
            "choice",
            (
                ("Repair it first, then apply · Recommended", "repair_first"),
                ("Skip it", "skip"),
            ),
            tooltip=(
                "Repair it first: when one of the app's lossless repairs can fix every problem "
                "the audit found, Apply shows the repair as its own step, repairs the file with "
                "a verified backup and its own Undo, checks it again and writes the tags only "
                "when the check passes. Other damage is skipped with its reason. Skip it: Apply "
                "leaves every damaged file out and says why."
            ),
        ),
        # 0.8.63: what Review's Apply does with an approved file of MPEG Layer II audio under an
        # .mp3 name (no damage; tags under that name are written only to Layer III audio).
        ScalarSettingRow(
            "approved_layer_ii_handling",
            "When an approved file is MPEG Layer II under .mp3",
            "approvedLayerIiHandlingComboBox",
            "What Apply does with an approved file of MPEG Layer II audio under an .mp3 name",
            "choice",
            (
                ("Leave it out and name the conversion · Recommended", "leave_out"),
                ("Convert it first, then apply", "convert_first"),
            ),
            tooltip=(
                "Leave it out: Apply leaves the file out and names the MPEG Layer II conversion, "
                "which you run yourself. Convert it first: Apply shows the conversion as its own "
                "step, converts the file to a real MP3 (a lossy re-encode, the original kept in "
                "the recovery folder, with its own Undo), checks it again and writes the tags. It "
                "converts only while MPEG Layer II under .mp3 is set to Convert to a real MP3 "
                "and ffmpeg has the MP3 encoder; otherwise Apply leaves the file out and says why."
            ),
        ),
        ScalarSettingRow(
            "truncated_frame_handling",
            "Truncated final MP3 frame",
            "truncatedFrameHandlingComboBox",
            "",
            "choice",
            _WRITE_REPAIR_CHOICES,
            tooltip=(
                "Files whose last MP3 frame was cut short fail the integrity check. Repair trims "
                "only that partial frame (at most ~26 ms that cannot be decoded) immediately "
                "before Full Auto writes the file, and only then: a track Full Auto does not write "
                "keeps its exact bytes. Undo follows the backup strategy above."
            ),
        ),
        ScalarSettingRow(
            "duration_header_handling",
            "Wrong duration header",
            "durationHeaderHandlingComboBox",
            "",
            "choice",
            _WRITE_REPAIR_CHOICES,
            tooltip=(
                "Files whose header gives players a wrong playing time (while every audio frame "
                "is there) fail the integrity check as repairable. Repair rewrites only the "
                "header, immediately before Full Auto writes the file, and checks that the "
                "decoded audio is identical; the original goes to the recovery folder."
            ),
        ),
        ScalarSettingRow(
            "write_confirmation_policy",
            safety.QUESTIONS.text,
            "writeConfirmationPolicyComboBox",
            safety.QUESTIONS.text,
            "choice",
            tuple((message.text, key) for key, message in safety.QUESTION_CHOICES.items()),
            terms=("confirmation", "prompt", "apply", "rename", "cover", "full auto"),
        ),
        ScalarSettingRow(
            "apply_changes_immediately",
            "Apply confirmation",
            "applyChangesImmediatelyCheckBox",
            "",
            "switch",
            text="Apply approved changes immediately (no confirmation window)",
            tooltip=(
                "A routine Apply or Rename can write or move files without asking again. "
                "Removing a date, genre, track or disc always asks and keeps a backup. BeatNeat "
                "still checks the source, verifies a backup, refuses collisions and records the "
                "change in Activity. File Undo depends on Backup strategy."
            ),
        ),
        # 0.8.61: how long one step of the checks before an Apply may go without progress.
        ScalarSettingRow(
            "apply_checks_stall_minutes",
            "Cancel stalled Apply checks after",
            "applyChecksStallMinutesSpinBox",
            "Minutes one step of the checks before an Apply may go without progress",
            "number",
            minimum=1,
            maximum=60,
            suffix=" min",
            terms=("stuck", "hang", "frozen", "preparing", "checks", "time limit"),
            tooltip=(
                "The checks before an Apply read the file and the library and change nothing. "
                "When one of their steps makes no progress for this long, the checks are "
                "cancelled, nothing is written, the approval stays and the message names the "
                "step. A step that keeps reporting progress (the playlist search, the recovery "
                "folder count) keeps going. Cancel ends the checks at any time. Default 5 minutes."
            ),
        ),
    )


class TagEditorSettingsGroup:
    """The Library tag editor, built when Tags and names opens."""

    def __init__(self, settings: UserSettings) -> None:
        self.tag_editor_enabled = WrappingCheckBox("Enable editing tags from Library")
        self.tag_editor_enabled.setObjectName("tagEditorEnabledCheckBox")
        self.tag_editor_enabled.setAccessibleName("Enable the Library tag editor")
        self.tag_editor_batch_size = QComboBox()
        self.tag_editor_batch_size.setObjectName("tagEditorBatchSizeComboBox")
        self.tag_editor_batch_size.setAccessibleName("Maximum tracks in one tag edit")
        self.tag_editor_batch_size.setMinimumHeight(24)
        for label, size in TAG_EDITOR_BATCH_CHOICES:
            self.tag_editor_batch_size.addItem(label, size)
        self.tag_editor_batch_size.setToolTip(
            "The most tracks one tag edit may preview. An edit of more than 256 tracks is "
            "previewed and written in chunks, with Pause, Continue and Cancel, one confirmation "
            "and one Undo for the whole edit."
        )
        self.tag_editor_custom_fields = QLineEdit()
        self.tag_editor_custom_fields.setObjectName("tagEditorCustomFieldsEdit")
        self.tag_editor_custom_fields.setAccessibleName("Custom fields BeatNeat can write")
        self.tag_editor_custom_fields.setMinimumHeight(24)
        self.tag_editor_custom_fields.setMaxLength(MAX_CUSTOM_FIELDS * 66)
        self.tag_editor_custom_fields.setPlaceholderText("ShelfCode, CollectionNote")
        self.tag_editor_custom_fields.setToolTip(
            "Enter field names separated by commas. Only explicit tag edits and CSV imports "
            "can write fields in this list."
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Tag editor", self.tag_editor_enabled)
        form.addRow("Maximum tracks per tag edit", self.tag_editor_batch_size)
        form.addRow("Custom fields BeatNeat can write", self.tag_editor_custom_fields)

    def set_values(self, settings: UserSettings) -> None:
        self.tag_editor_enabled.setChecked(settings.tag_editor_enabled)
        self._select_batch_size(settings.tag_editor_batch_size)
        self.tag_editor_custom_fields.setText(", ".join(settings.tag_editor_custom_fields))

    def _select_batch_size(self, size: int | None) -> None:
        """Select the saved size; another number (from the API or a profile) is listed too."""

        box = self.tag_editor_batch_size
        index = box.findData(size)
        if index < 0:
            box.addItem(f"{size:,} tracks · current", size)
            index = box.count() - 1
        box.setCurrentIndex(index)

    def values(self) -> dict[str, Any]:
        return {
            "tag_editor_enabled": self.tag_editor_enabled.isChecked(),
            "tag_editor_batch_size": self.tag_editor_batch_size.currentData(),
            "tag_editor_custom_fields": [
                name
                for raw in self.tag_editor_custom_fields.text().split(",")
                if (name := raw.strip())
            ],
        }


class WriteSafetySettingsGroup:
    """Settings > Safety: the tag-write rehearsal and the failure-class isolation."""

    def __init__(self, settings: UserSettings) -> None:
        self.tag_names_allow_overwrite = WrappingCheckBox("Replace existing tags from names")
        self.tag_names_allow_overwrite.setObjectName("tagNamesOverwriteCheckBox")
        self.tag_names_allow_overwrite.setAccessibleName(
            "Allow name patterns to replace filled tags"
        )
        self.rehearse = WrappingCheckBox("Rehearse each tag write in the preview")
        self.rehearse.setObjectName("rehearseTagWritesCheckBox")
        self.rehearse.setAccessibleName("Rehearse each tag write in memory during previews")
        self.rehearse.setToolTip(
            "On by default. A single Apply, Full Auto (each track before its first write, and "
            "its preview), a credits repair, release-identity repair or artist-name unification "
            "applies the writer's own changes to each MP3/MP2 file's tag in memory, reads the "
            "result back and runs the staged copy's checks (exact values, credits, the tag "
            "preservation invariant). A file that would fail is refused before any write, as "
            "'not writable staging (predicted)', instead of stopping the write later. Nothing "
            "is written; it adds one tag read per file."
        )
        self.isolate_class = WrappingCheckBox("Leave out every file of a refused class at once")
        self.isolate_class.setObjectName("isolateFailureClassCheckBox")
        self.isolate_class.setAccessibleName(
            "Leave out every file of a refused class in one isolation round"
        )
        self.isolate_class.setToolTip(
            "On by default. When a batch write is refused because one exact value cannot be "
            "written or read back (for example a credits repair's comment frame), the other "
            "files whose plan writes that same value are left out with it, so one refused "
            "pattern uses one isolation round and the remaining files are still written."
        )
        self.restore_genres = WrappingCheckBox("A credits repair restores joined genres")
        self.restore_genres.setObjectName("creditsRestoreGenresCheckBox")
        self.restore_genres.setAccessibleName(
            "A credits repair restores genres an earlier save joined with a slash"
        )
        self.restore_genres.setToolTip(
            "On by default. An ID3v2.3 save of an older BeatNeat version joined a file's "
            'genres into one value ("Art Pop/Art Rock"). When a retained backup or a '
            "byte-identical copy proves the original genres, the credits repair writes them "
            "back exactly, as several genres; the first becomes the file's genre, as it was read "
            "before. Off: they stay joined and the audit names them 'genre values joined'."
        )
        self.restore_v1_comment = WrappingCheckBox("A credits repair restores ID3v1 comments")
        self.restore_v1_comment.setObjectName("creditsRestoreId3v1CommentCheckBox")
        self.restore_v1_comment.setAccessibleName(
            "A credits repair restores the ID3v1 trailer comment an earlier save emptied"
        )
        self.restore_v1_comment.setToolTip(
            "On by default. Saves of older BeatNeat versions rebuilt an MP3's ID3v1 trailer "
            "from its ID3v2 tag and left the trailer's comment empty. When the evidence proves the "
            "original comment, the credits repair writes it back into the trailer exactly (at "
            "most 30 Latin-1 characters; a file without a trailer is not given one). Off: the "
            "audit names it 'id3v1 comment'."
        )
        self.restore_copied_comment = WrappingCheckBox(
            "Removing a copied comment frame restores an emptied ID3v1 comment"
        )
        self.restore_copied_comment.setObjectName("commentFramesRestoreTrailerCheckBox")
        self.restore_copied_comment.setAccessibleName(
            "Write the ID3v1 comment back when a copied comment frame is its only copy"
        )
        self.restore_copied_comment.setToolTip(
            "On by default. Writes of older BeatNeat versions saved the ID3v1 trailer's "
            "comment as an ID3v2 frame 'COMM:ID3v1 Comment:eng'; Tools > Copied comments "
            "removes the frames evidence proves a write added, and only while the trailer still "
            "holds the comment. When an older save also emptied the trailer's comment, the frame "
            "is the file's only copy: on, the same write puts the evidence's comment back into "
            "the trailer exactly and removes the frame; off, such files keep the frame and the "
            "audit names them 'trailer comment emptied'."
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Tags from names", self.tag_names_allow_overwrite)
        form.addRow("Rehearse tag writes", self.rehearse)
        form.addRow("Isolate a refused class", self.isolate_class)
        form.addRow(
            field_caption("credits_restore_genres", "Restore joined genres"), self.restore_genres
        )
        form.addRow(
            field_caption("credits_restore_id3v1_comment", "Restore ID3v1 comments"),
            self.restore_v1_comment,
        )
        form.addRow(
            field_caption(
                "comment_frames_restore_trailer", "Restore the comment with a copied frame"
            ),
            self.restore_copied_comment,
        )

    def set_values(self, settings: UserSettings) -> None:
        self.tag_names_allow_overwrite.setChecked(settings.tag_names_allow_overwrite)
        self.rehearse.setChecked(settings.rehearse_tag_writes)
        self.isolate_class.setChecked(settings.isolate_failure_class)
        self.restore_genres.setChecked(settings.credits_restore_genres)
        self.restore_v1_comment.setChecked(settings.credits_restore_id3v1_comment)
        self.restore_copied_comment.setChecked(settings.comment_frames_restore_trailer)

    def values(self) -> dict[str, Any]:
        return {
            "tag_names_allow_overwrite": self.tag_names_allow_overwrite.isChecked(),
            "rehearse_tag_writes": self.rehearse.isChecked(),
            "isolate_failure_class": self.isolate_class.isChecked(),
            "credits_restore_genres": self.restore_genres.isChecked(),
            "credits_restore_id3v1_comment": self.restore_v1_comment.isChecked(),
            "comment_frames_restore_trailer": self.restore_copied_comment.isChecked(),
        }


class ReviewerValuesSettingsGroup:
    """Settings rows for values supplied by the user."""

    def __init__(self, settings: UserSettings) -> None:
        self.without_research = WrappingCheckBox("Approve reviewer values without a research pass")
        self.without_research.setObjectName("approveValuesWithoutResearchCheckBox")
        self.without_research.setAccessibleName(
            "Approve reviewer-supplied values for tracks that were never identified"
        )
        self.without_research.setToolTip(
            "On by default. Approving values you supply yourself with Approve Values for "
            "a track that was never identified records a minimal manual identification "
            "run first: no research and no provider request, bound to the file exactly as "
            "scanned. Off: identify or research the track first."
        )
        self.letters = WrappingCheckBox(words.LETTERS_SETTING())
        self.letters.setObjectName("reviewGarbledLettersCheckBox")
        self.letters.setAccessibleName(self.letters.text())
        self.import_blank_cells = QComboBox()
        self.import_blank_cells.setObjectName("tagImportBlankCellsComboBox")
        self.import_blank_cells.setAccessibleName("Blank cells in CSV tag imports")
        self.import_blank_cells.addItem("Keep current tags", "keep")
        self.import_blank_cells.addItem("Clear mapped tags", "clear")
        self.import_blank_cells.setToolTip(
            "Choose what happens to current tags when a mapped CSV cell is empty."
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Approve values without research", self.without_research)
        form.addRow("Garbled letters", self.letters)
        form.addRow("Blank cells", self.import_blank_cells)

    def set_values(self, settings: UserSettings) -> None:
        self.without_research.setChecked(settings.approve_values_without_research)
        self.letters.setChecked(settings.review_garbled_letters)
        self.import_blank_cells.setCurrentIndex(
            self.import_blank_cells.findData(settings.tag_import_blank_cells)
        )

    def values(self) -> dict[str, Any]:
        return {
            "approve_values_without_research": self.without_research.isChecked(),
            "review_garbled_letters": self.letters.isChecked(),
            "tag_import_blank_cells": self.import_blank_cells.currentData(),
        }
