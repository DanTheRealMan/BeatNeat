"""Settings > Covers: embedding and folder artwork preferences."""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

from PySide6.QtWidgets import QAbstractSpinBox, QFormLayout, QHBoxLayout, QLabel, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui import messages_pages as words
from beatneat.ui.documentation_workspace import DocumentationLinkButton
from beatneat.ui.settings_captions import field_caption
from beatneat.ui.settings_deferred import DeferredDisplayRow
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors
from beatneat.ui.settings_workspace import read_only_status

_SIZE_GUIDANCE = DeferredDisplayRow(
    "artworkSizeGuidance",
    "Choosing a size",
    "1,000 px: compact · 2,000 px: balanced · 3,000 px: high quality · "
    "5,000+ px: large tags and limited compatibility. Images are scaled proportionally.",
    advanced=True,
)
_CAPABILITY = DeferredDisplayRow(
    "artworkAvailabilityLabel",
    "Current capability",
    words.SETTINGS_COVER_STATUS.text,
    advanced=False,
)
_MAX_DIMENSION = "artwork_max_dimension"


class ArtworkWriteSettingsGroup(ScalarSettingsEditors):
    displays = (_SIZE_GUIDANCE, _CAPABILITY)
    rows = (
        ScalarSettingRow(
            "allow_web_artwork_in_full_auto",
            "Web fallback policy",
            "allowWebArtworkInFullAutoCheckBox",
            "",
            "switch",
            text="Allow reviewed web-search candidates in Full Auto",
            tooltip=(
                "Disabled by default. Broad web results are less authoritative than exact album "
                "sources. When on, Full Auto embeds a web-search cover only if it was chosen in an "
                "artwork review for that track (passed by an automation client); an unreviewed web "
                "result still needs manual Review."
            ),
        ),
        ScalarSettingRow(
            _MAX_DIMENSION,
            "Maximum dimension (px)",
            "artworkMaxDimensionSpinBox",
            "",
            "number",
            minimum=300,
            maximum=10_000,
            step=100,
            tooltip="Larger full-resolution images are scaled proportionally before embedding.",
        ),
        ScalarSettingRow(
            "artwork_preserve_capped_originals",
            "Full-size original",
            "artworkPreserveCappedOriginalsCheckBox",
            "",
            "switch",
            text="Keep the original when downsizing a cover",
            tooltip="Preview a full-size Folder image when a manual cover write scales it down.",
        ),
        ScalarSettingRow(
            "artwork_folder_image_format",
            "Folder image format",
            "artworkFolderImageFormatComboBox",
            "Folder image format",
            "choice",
            (("Keep the cover's format", "original"), ("Always JPEG", "jpeg")),
        ),
        ScalarSettingRow(
            "folder_art_find_album_folders_outside_audit",
            "Folder artwork scope",
            "folderArtFindAlbumFoldersOutsideAuditCheckBox",
            "",
            "switch",
            text="Also find the same album's folders outside the audit",
        ),
        ScalarSettingRow(
            "cover_write_skip_identical",
            "Identical covers",
            "coverWriteSkipIdenticalCheckBox",
            "",
            "switch",
            text="Skip identical front covers",
        ),
        ScalarSettingRow(
            "cover_write_keep_larger_existing",
            "Larger covers",
            "coverWriteKeepLargerExistingCheckBox",
            "",
            "switch",
            text="Keep larger front covers",
        ),
        ScalarSettingRow(
            "artwork_save_back_cover",
            "Back cover file",
            "artworkSaveBackCoverCheckBox",
            "",
            "switch",
            text="Save the approved release's back cover as a file",
        ),
        ScalarSettingRow(
            "artwork_save_disc_images",
            "Disc image files",
            "artworkSaveDiscImagesCheckBox",
            "",
            "switch",
            text="Save proven disc images as files",
        ),
        ScalarSettingRow(
            "embed_artwork",
            "Embedding",
            "embedArtworkCheckBox",
            "",
            "switch",
            text="Embed approved edition-correct artwork",
            tooltip=(
                "Every cover write: Embed, the selected cover Apply and Approve & Apply embed "
                "after the tags, cover-only writes and Full Auto. Requires an explicit image "
                "preview and verified backup before atomic promotion."
            ),
        ),
        ScalarSettingRow(
            "artwork_selection",
            words.COVER_SELECTION.text,
            "artworkSelectionComboBox",
            "",
            "choice",
            (
                (words.COVER_RANKED.text, "ranked"),
                (words.COVER_MANUAL.text, "manual"),
                (words.COVER_CONFIDENT.text, "high_confidence"),
            ),
            tooltip=words.COVER_SELECTION_HELP(),
            terms=("automatic cover", "artwork selection", "manual cover"),
        ),
        ScalarSettingRow(
            "artwork_replacement",
            words.COVER_REPLACEMENT.text,
            "artworkReplacementComboBox",
            "",
            "choice",
            (
                (words.COVER_MATCH.text, "higher_confidence"),
                (words.COVER_QUALITY.text, "better_quality"),
            ),
            tooltip=words.COVER_REPLACEMENT_HELP(),
            terms=("artwork replacement", "upgrade cover", "better quality"),
        ),
        ScalarSettingRow(
            "artwork_scope",
            words.COVER_SCOPE.text,
            "artworkScopeComboBox",
            "",
            "choice",
            (
                (words.COVER_ASK.text, "ask"),
                (words.COVER_SELECTED.text, "selected"),
                (words.COVER_ALBUM.text, "album"),
            ),
            tooltip=words.COVER_SUMMARY(),
            terms=("cover scope", "artwork scope", "album tracks", "selected songs"),
        ),
        ScalarSettingRow(
            "confirm_artwork_replacement",
            "Replacement prompt",
            "confirmArtworkReplacementCheckBox",
            "",
            "switch",
            text="Confirm before replacing embedded artwork",
            tooltip=(
                "When enabled, Embed selected artwork asks for an additional confirmation. "
                "Exact source validation, verified backup, and transaction history remain enforced "
                "when this optional dialog is disabled."
            ),
        ),
    )

    def __init__(self, settings: UserSettings, show_documentation: Callable[[str], None]) -> None:
        super().__init__(settings)
        self._show_documentation = show_documentation
        dimension = cast(QSpinBox, self.controls[_MAX_DIMENSION])
        dimension.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.PlusMinus)
        dimension.setAccelerated(True)

    def add_rows(self, form: QFormLayout) -> None:
        for row in self.rows:
            form.addRow(field_caption(row.field, row.label), self.controls[row.field])
            if row.field == "artwork_save_disc_images":
                form.addRow(_SIZE_GUIDANCE.topic, self._size_guidance())
        form.addRow(
            _CAPABILITY.topic,
            read_only_status(_CAPABILITY.description, _CAPABILITY.control, tone="ok"),
        )

    def _size_guidance(self) -> QWidget:
        guidance = QWidget()
        guidance.setObjectName(_SIZE_GUIDANCE.control)
        layout = QHBoxLayout(guidance)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        note = QLabel(_SIZE_GUIDANCE.description)
        note.setObjectName("artworkDimensionGuidance")
        note.setWordWrap(True)
        layout.addWidget(note, 1)
        layout.addWidget(DocumentationLinkButton("settings", self._show_documentation))
        return guidance
