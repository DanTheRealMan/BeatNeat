"""Token-generated Qt stylesheets for the BeatNeat desktop workbench."""

from __future__ import annotations

import math
from pathlib import Path
from string import Template
from typing import Final

from beatneat.ui.activity_tools_styles import activity_tools_stylesheet
from beatneat.ui.albums_styles import albums_stylesheet
from beatneat.ui.analytics_styles import analytics_stylesheet
from beatneat.ui.genres_time_style import genres_time_stylesheet
from beatneat.ui.guidance_theme import guidance_stylesheet
from beatneat.ui.home_cards_styles import home_cards_stylesheet
from beatneat.ui.library_theme import library_stylesheet
from beatneat.ui.review_theme import review_stylesheet
from beatneat.ui.settings_styles import settings_stylesheet
from beatneat.ui.shell_styles import shell_stylesheet
from beatneat.ui.tool_page_styles import tool_page_stylesheet

READ_ONLY_BADGE = (
    "SAFE TRANSACTION MODE  ·  Scans and provider lookups are read-only. Apply and artwork "
    "embedding write only after explicit review, verified backup/staging, and authorization. "
    "Activity and restart-safe Undo are available."
)

_GEOMETRY: Final = {
    "row_height": "28px",
    # space-4 and radius-lg of the design system (docs/ui/design-spec.md).
    "panel_padding": "16px",
    "panel_gap": "16px",
    "panel_radius": "10px",
    "control_radius": "8px",
    # radius-pill for badges and chips: Qt draws no rounding at all when a radius exceeds half
    # the widget's height, so it stays below half of the smallest badge (Small text).
    "badge_radius": "8px",
    "key_radius": "4px",
    "pointer_min": "24px",
}

# 0.8.36 (part RD, V-10): the design system's spacing steps on the 4 px grid (space-1 to space-6);
# layout margins and gaps use these (a padding that offsets a 1 px border may sit one below).
SPACE: Final[dict[int, int]] = {1: 4, 2: 8, 3: 12, 4: 16, 5: 24, 6: 32}

# The Text size setting (``font_size``): one factor multiplies every type style and every row.
TEXT_SIZE_FACTORS: Final[dict[str, float]] = {
    "small": 0.9,
    "medium_small": 0.95,
    "medium": 1.0,
    "medium_large": 1.1,
    "large": 1.2,
}

# The Row height setting (``table_row_height_mode``): table and list rows at Medium text.
ROW_HEIGHT_MODES: Final[dict[str, int]] = {
    "compact": 24,
    "standard": 28,
    "comfortable": 32,
    "spacious": 36,
}

# No row is shorter than the smallest pointer target (size-target).
MINIMUM_ROW_HEIGHT: Final = 24

# The eight type styles in points at Medium text (body-strong is body at weight 600), and
# 0.8.60's Settings group title (26 px at Medium text).
TYPE_SCALE: Final[dict[str, float]] = {
    "title": 22.0,
    "group_title": 19.5,
    "heading": 13.0,
    "body": 10.0,
    "label": 9.0,
    "caption": 8.5,
    "mono": 8.5,
    "key": 8.5,
}

# The three faces and their fallbacks: the bundled open-licensed family first
# (ui/fonts.py registers it at start), then the Windows face that carried the role before.
DISPLAY_FAMILIES: Final = (
    "Barlow",
    "Barlow SemiBold",
    "Bahnschrift SemiBold",
    "Bahnschrift",
    "Segoe UI Semibold",
    "Segoe UI",
)
TEXT_FAMILIES: Final = ("IBM Plex Sans", "Segoe UI Variable", "Segoe UI")
MONO_FAMILIES: Final = ("IBM Plex Mono", "Cascadia Mono", "Consolas")


def _family_list(families: tuple[str, ...], generic: str) -> str:
    return ", ".join(f'"{family}"' for family in families) + f", {generic}"


THEME_TOKENS: Final[dict[str, dict[str, str]]] = {
    # Every colour comes from the design system's tokens.json (docs/ui/design-spec.md, "Tokens
    # and roles"); the Qt key is named in each token's usage note.
    "midnight": {
        **_GEOMETRY,
        "bg": "#0A0C11",
        "sunk": "#070910",
        "surface": "#111621",
        "raised": "#182031",
        "raised2": "#1E2739",
        "line": "#242D3F",
        "line_strong": "#6A7691",
        "scroll_track": "#182031",
        "scroll_thumb": "#7E8AA2",
        "scroll_thumb_hover": "#A5AFC2",
        "text": "#E8ECF4",
        "text2": "#A5AFC2",
        "muted": "#8C97AC",
        "accent": "#7C8CF8",
        "accent2": "#9AA6FF",
        "accent_ink": "#080A10",
        "accent_bg": "#222943",
        "focus": "#7C8CF8",
        "ok": "#43C79B",
        "ok_bg": "#193235",
        "danger": "#EE7B73",
        "danger_bg": "#34262E",
        "write_danger": "#8F4D12",
        "write_danger_hover": "#9B5514",
        "write_danger_text": "#FFF3E1",
        "write_text": "#E9A94C",
        "write_soft": "#2D221E",
        "toast": "#252F45",
        "on_toast": "#E8ECF4",
        "toast_muted": "#B3BCCC",
        "toast_write": "#E9A94C",
        "chart_1": "#6F7FF0",
        "chart_2": "#D8609C",
        "chart_3": "#7FA02E",
        "chart_other": "#8C97AC",
        "chart_seq_1": "#3D48A8",
        "chart_seq_2": "#5463D8",
        "chart_seq_3": "#7C8CF8",
        "chart_seq_4": "#AAB4FF",
    },
    "light": {
        **_GEOMETRY,
        "bg": "#E7EAF0",
        "sunk": "#DDE1E8",
        "surface": "#FFFFFF",
        "raised": "#F4F6F9",
        "raised2": "#E9ECF5",
        "line": "#D2D7E0",
        "line_strong": "#7A8396",
        "scroll_track": "#DDE1E8",
        "scroll_thumb": "#7A8699",
        "scroll_thumb_hover": "#586579",
        "text": "#171A22",
        "text2": "#4C5567",
        "muted": "#5F697C",
        "accent": "#4555D8",
        "accent2": "#3644C4",
        "accent_ink": "#FFFFFF",
        "accent_bg": "#ECEEFB",
        "focus": "#4555D8",
        "ok": "#0E7A5A",
        "ok_bg": "#E7F2EE",
        "danger": "#B8352B",
        "danger_bg": "#F8EBEA",
        "write_danger": "#A4510E",
        "write_danger_hover": "#8C4208",
        "write_danger_text": "#FFFFFF",
        "write_text": "#93490C",
        "write_soft": "#F4EAE2",
        "toast": "#1F2430",
        "on_toast": "#FFFFFF",
        "toast_muted": "#C9CEDA",
        "toast_write": "#F1BC70",
        "chart_1": "#4555D8",
        "chart_2": "#C83E86",
        "chart_3": "#6A8F1A",
        "chart_other": "#5F697C",
        "chart_seq_1": "#9AA3EE",
        "chart_seq_2": "#6E7AE4",
        "chart_seq_3": "#4555D8",
        "chart_seq_4": "#2F3BA8",
    },
}

# The saved theme values: the two token themes, and "system", which follows the Windows light
# or dark setting (ui/appearance.py resolves it at start and on every change).
THEME_CHOICES: Final = ("system", "midnight", "light")

_ICONS: Final = Path(__file__).resolve().parents[1] / "assets" / "icons"

_STYLESHEET: Final = Template(
    """
    QMainWindow, QWidget {
        background: $bg;
        color: $text;
        font-family: $family_text;
        font-size: $font_body;
    }
    QWidget[actionOverflowLayout="true"], QFrame[jobControls="true"],
    QFrame[jobControls="true"] QLabel {
        background: transparent;
        border: 0;
    }
    QDialog {
        background: $surface;
        color: $text;
    }
    QDialog QLabel, QDialog QCheckBox {
        background: transparent;
    }
    QLabel[typeStyle="title"] {
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel[typeStyle="heading"], QLabel#evidenceInspectorTitle,
    QLabel#settingDetailsHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel[typeStyle="body"] {
        font-family: $family_text;
        font-size: $font_body;
    }
    QLabel[typeStyle="bodyStrong"] {
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QLabel[typeStyle="label"] {
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel[typeStyle="caption"] {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel[typeStyle="caption"][state="connected"] {
        color: $ok;
        font-size: $font_body;
    }
    QLabel[typeStyle="caption"][state="other"] {
        font-size: $font_body;
    }
    QWidget#aiAppsPanel, QFrame#aiAppsPart {
        background: transparent;
        border: 0;
    }
    QFrame[rowLine="true"] {
        background: $line;
        border: 0;
    }
    QLabel[typeStyle="mono"] {
        font-family: $family_mono;
        font-size: $font_mono;
    }
    QLabel[typeStyle="key"] {
        font-family: $family_mono;
        font-size: $font_key;
        font-weight: 600;
    }
    QFrame#topBar {
        background: $surface;
        border-bottom: 1px solid $line;
    }
    QLabel#topBarWordmark {
        color: $text;
        letter-spacing: 1px;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#topBarIcon {
        background: transparent;
    }
    QLabel#versionChip {
        color: $text2;
        background: $raised2;
        border: 1px solid $raised2;
        border-radius: $badge_radius;
        padding: 2px 8px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QComboBox#topBarThemeSwitch {
        min-width: 108px;
    }
    QWidget#navigationPanel {
        background: $surface;
        border-right: 1px solid $line;
    }
    QPushButton#navigationCollapseButton {
        color: $text2;
        background: transparent;
        border: 2px solid transparent;
        border-radius: $control_radius;
        min-height: $pointer_min;
        padding: 0 12px;
        text-align: left;
    }
    QPushButton#navigationCollapseButton[narrow="true"] {
        padding: 0;
        text-align: center;
    }
    QPushButton#navigationCollapseButton:hover {
        color: $text;
        background: $raised;
    }
    QPushButton#navigationCollapseButton:focus {
        border: 2px solid $focus;
    }
    QLabel#brandMark {
        color: $text;
        letter-spacing: 1px;
        padding: 22px 18px 2px 18px;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#brandSubtitle {
        color: $muted;
        padding: 0 18px 18px 18px;
        font-size: $font_caption;
    }
    QListWidget#navigationRail {
        background: transparent;
        border: 0;
        outline: 0;
        padding: 0;
    }
    QListWidget#navigationRail::item:focus {
        border: 2px solid $focus;
    }
    QWidget#secondaryNavigationItem {
        background: transparent;
        border-top: 1px solid $line;
    }
    QLabel#secondaryNavigationLabel {
        color: $text2;
        background: transparent;
        border: 0;
    }
    QFrame#environmentCard {
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
        margin: 10px;
    }
    QFrame#environmentCard QLabel {
        background: transparent;
        border: 0;
        padding: 1px 0;
        font-size: $font_caption;
    }
    QLabel#environmentTitle {
        color: $muted;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#libraryTitle, QLabel#reviewTitle, QLabel#settingsTitle,
    QLabel#duplicatesTitle, QLabel#historyTitle, QLabel#researchTitle,
    QLabel#designSpecTitle, QLabel#dialogTitle {
        color: $text;
        padding: 0;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QFrame#researchWorkspace {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
        margin: $panel_gap;
    }
    QLabel#researchBadge {
        color: $accent;
        background: $accent_bg;
        border: 1px solid $accent_bg;
        border-radius: $badge_radius;
        padding: 4px 8px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#researchBoundary {
        color: $text2;
        background: $sunk;
        border: 1px solid $line;
        border-radius: $control_radius;
        padding: 12px;
        font-family: $family_mono;
        font-size: $font_mono;
    }
    QLabel#designRules {
        color: $text2;
        background: $sunk;
        border: 1px solid $line;
        border-radius: $control_radius;
        padding: 9px;
        font-family: $family_mono;
        font-size: $font_mono;
    }
    QFrame#pipelineRibbon, QFrame#libraryScopePanel, QFrame#libraryInventoryPanel {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#pipelineRibbon QLabel,
    QLabel#libraryPanelTitle, QLabel#scopeSnapshotNote,
    QLabel#inventoryFilterCount {
        background: transparent;
        border: 0;
    }
    QLabel#libraryPanelTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#scopeSnapshotNote, QLabel#pipelineActionContext {
        color: $muted;
        font-size: $font_caption;
    }
    QFrame#pipelineRibbon QPushButton[stageState="next"] {
        background: $sunk;
        border: 1px solid $line;
        border-radius: $control_radius;
        text-align: left;
    }
    QFrame#pipelineRibbon QPushButton[stageState="done"] {
        background: $ok_bg;
        border: 1px solid $ok;
        border-radius: $control_radius;
        text-align: left;
    }
    QFrame#pipelineRibbon QPushButton[stageState="current"] {
        background: $raised2;
        border: 1px solid $accent;
        border-radius: $control_radius;
        text-align: left;
    }
    QFrame#pipelineRibbon QPushButton[stageState="danger"] {
        background: $write_danger;
        border: 1px solid $write_danger;
        border-radius: $control_radius;
        color: $write_danger_text;
        text-align: left;
    }
    QFrame#pipelineRibbon QPushButton[stageState="danger"]:hover {
        background: $write_danger_hover;
        border-color: $write_danger_hover;
    }
    QFrame#pipelineRibbon QPushButton[stageState="danger"] QLabel {
        color: $write_danger_text;
    }
    QFrame#pipelineRibbon QPushButton:hover {
        border-color: $accent;
    }
    QLabel#pipelineStageNumber {
        color: $accent;
        font-family: $family_mono;
        font-size: $font_key;
        font-weight: 600;
    }
    QFrame#pipelineRibbon QPushButton[stageState="done"] QLabel#pipelineStageNumber {
        color: $ok;
    }
    QLabel[pipelineStageCount="true"] {
        color: $text2;
        font-weight: 600;
    }
    QLabel[pipelineStageName="true"] {
        color: $text;
        font-weight: 600;
    }
    QLabel#pipelineArrow1, QLabel#pipelineArrow2, QLabel#pipelineArrow3,
    QLabel#pipelineArrow4, QLabel#pipelineArrow5 {
        color: $muted;
        background: transparent;
        border: 0;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QFrame#reviewQueuePanel, QFrame#reviewInspectorPanel {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QScrollArea#reviewInspectorScroll {
        background: transparent;
        border: 0;
    }
    QFrame#reviewDecisionBar {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#reviewDecisionBar QLabel {
        background: transparent;
    }
    QFrame#pipelineLibraryGroup, QFrame#pipelineReviewGroup {
        background: $sunk;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QFrame#pipelineLibraryGroup {
        border-top: 2px solid $accent;
    }
    QFrame#pipelineReviewGroup {
        border-top: 2px solid $accent2;
    }
    QLabel[pipelineGroupCaption="true"] {
        color: $text2;
        background: transparent;
        border: 0;
        letter-spacing: 0.6px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#reviewApplyTitle {
        color: $accent;
        padding-right: 4px;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#reviewOperatorGuidance {
        color: $muted;
    }
    QLabel#reviewActionStatus {
        color: $text;
        font-weight: 600;
    }
    QFrame#reviewQueuePanel[phaseActive="true"] {
        border: 1px solid $accent;
    }
    QFrame#reviewDecisionBar[phaseActive="true"] {
        border: 1px solid $write_text;
    }
    QLabel#reviewPathValue {
        color: $muted;
        font-family: $family_mono;
        font-size: $font_mono;
    }
    QWidget#reviewCoverSide {
        background: transparent;
    }
    QWidget#currentCoverArtPanel {
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QLabel#currentCoverArtTitle {
        color: $text;
        background: transparent;
        border: 0;
        font-weight: 600;
    }
    QLabel#currentCoverArtPreview {
        color: $text2;
        background: $sunk;
        border: 1px solid $line;
        border-radius: $control_radius;
        padding: 3px;
    }
    QLabel#currentCoverArtStatus {
        color: $muted;
        background: transparent;
        border: 0;
        font-size: $font_caption;
    }
    QCheckBox#keepCurrentArtworkCheckBox {
        background: transparent;
    }
    QLabel#proposedCoverArtTitle {
        color: $text;
        background: transparent;
        border: 0;
        font-weight: 600;
        margin-top: 5px;
    }
    QLabel#proposedCoverArtPreview {
        color: $text2;
        background: $sunk;
        border: 1px solid $line;
        border-radius: $control_radius;
        padding: 3px;
    }
    QLabel#proposedCoverArtPreview[approvalState="pending"] {
        border: 2px solid $accent;
        background: $accent_bg;
    }
    QLabel#proposedCoverArtPreview[approvalState="approved"] {
        border: 2px solid $accent;
        background: $sunk;
    }
    QLabel#proposedCoverArtPreview[approvalState="kept"] {
        border: 2px solid $line_strong;
        background: $sunk;
    }
    QLabel#proposedCoverArtStatus {
        color: $muted;
        background: transparent;
        border: 0;
        font-size: $font_caption;
    }
    QListWidget#artworkThumbnailList, QListView#reviewCoverStrip {
        background: $sunk;
        border: 1px solid $line;
        border-radius: $control_radius;
        outline: 0;
    }
    QListWidget#artworkThumbnailList::item, QListView#reviewCoverStrip::item {
        color: $text2;
        background: $raised;
        border: 2px solid transparent;
        border-radius: $control_radius;
        margin: 4px;
        padding: 5px;
    }
    QListView#reviewCoverStrip::item {
        margin: 2px;
        padding: 2px;
    }
    QListWidget#artworkThumbnailList::item:hover, QListView#reviewCoverStrip::item:hover {
        background: $raised2;
        border-color: $line_strong;
    }
    QListWidget#artworkThumbnailList[proposalState="pending"]::item:selected,
    QListView#reviewCoverStrip[proposalState="pending"]::item:selected {
        color: $accent;
        background: $accent_bg;
        border-color: $accent;
    }
    QListWidget#artworkThumbnailList[proposalState="approved"]::item:selected,
    QListView#reviewCoverStrip[proposalState="approved"]::item:selected {
        color: $accent;
        background: $raised;
        border-color: $accent;
    }
    QLabel#pipelineStage1Detail, QLabel#pipelineStage2Detail,
    QLabel#pipelineStage3Detail, QLabel#pipelineStage4Detail,
    QLabel#pipelineStage5Detail, QLabel#pipelineStage6Detail {
        color: $text2;
        font-size: $font_caption;
    }
    QFrame#pipelineNextActionPanel {
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QLabel#pipelineActionCaption {
        color: $accent;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QPushButton#pipelineNextActionButton {
        color: $accent_ink;
        background: $accent;
        border-color: $accent2;
        font-weight: 600;
    }
    QPushButton#pipelineNextActionButton:hover {
        background: $accent2;
    }
    QFrame#identificationActivityBar {
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: $control_radius;
    }
    QFrame#fullAutoDecisionPanel {
        background: $sunk;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#fullAutoHeadline {
        font-family: $family_display;
        color: $text;
        font-size: $font_heading;
        font-weight: 600;
        background: transparent;
    }
    QFrame#fullAutoReason {
        background: $raised;
        border: 0;
    }
    QLabel#fullAutoStudioIcon, QLabel#fullAutoStudioTitle, QLabel#fullAutoStudioFinished,
    QFrame#fullAutoReason QLabel, QFrame#fullAutoStudioDetail QLabel#fullAutoStudioSectionTitle,
    QFrame#fullAutoStudioDetail QLabel#fullAutoStudioEvidence, QLabel#fullAutoStudioSummary {
        background: transparent;
    }
    QTreeWidget#fullAutoGroups {
        background: $surface;
        alternate-background-color: $surface;
        border: 1px solid $line;
    }
    QTreeWidget#fullAutoGroups::item {
        padding: 4px 8px;
        min-height: 24px;
    }
    QLabel#fullAutoStudioTitle, QLabel#fullAutoStudioSectionTitle {
        color: $text;
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QLabel#fullAutoStudioState {
        border-radius: $badge_radius;
        padding: 3px 8px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#fullAutoStudioState[state="idle"] {
        color: $text2;
        background: $raised2;
        border: 1px solid $raised2;
    }
    QLabel#fullAutoStudioState[state="running"] {
        color: $accent;
        background: $accent_bg;
        border: 1px solid $accent_bg;
    }
    QLabel#fullAutoStudioState[state="attention"] {
        color: $text2;
        background: transparent;
        border: 1px solid $line_strong;
    }
    QLabel#fullAutoStudioState[state="blocked"] {
        color: $danger;
        background: transparent;
        border: 1px solid $danger;
    }
    QLabel#fullAutoStudioState[state="ok"] {
        color: $ok;
        background: $ok_bg;
        border: 1px solid $ok_bg;
    }
    QLabel#fullAutoStudioState[state="error"] {
        color: $danger;
        background: $danger_bg;
        border: 1px solid $danger_bg;
    }
    QLabel#fullAutoStudioSummary, QLabel#fullAutoStudioEvidence,
    QLabel#fullAutoStudioLegend, QLabel#fullAutoStudioCurrent,
    QLabel#fullAutoStudioArrow {
        color: $muted;
    }
    QLabel#fullAutoStudioFieldName {
        color: $text2;
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QLabel#fullAutoStudioChosen {
        color: $text2;
        background: $raised;
        border: 1px solid $line;
        border-radius: $badge_radius;
        padding: 2px 6px;
    }
    QLabel#fullAutoStudioChosen[decisionState="proposed"] {
        color: $accent;
        background: $accent_bg;
        border-color: $accent_bg;
    }
    QLabel#fullAutoStudioChosen[decisionState="approved"] {
        color: $ok;
        background: $ok_bg;
        border-color: $ok_bg;
    }
    QLabel#fullAutoStudioChosen[decisionState="undone"] {
        color: $text2;
        background: $raised2;
        border-color: $raised2;
    }
    QFrame#fullAutoStudioDetail {
        background: $sunk;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QFrame#fullAutoStudioQueue,
    QListWidget#fullAutoStudioActivity, QTableView#fullAutoStudioQueueTable {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QProgressBar#fullAutoStudioProgress {
        min-height: 20px;
        max-height: 20px;
    }
    QLabel#identificationActivityStatus {
        color: $text2;
        background: transparent;
        border: 0;
    }
    QPushButton#cancelIdentificationButton {
        color: $danger;
        border-color: $danger;
    }
    QLabel#comparisonCurrentCaption, QLabel#comparisonProposedCaption {
        color: $muted;
        min-width: 62px;
        font-size: $font_caption;
    }
    QLabel[changed="true"] {
        color: $accent;
        background: $accent_bg;
        border: 1px solid $accent_bg;
        border-radius: $badge_radius;
        padding: 1px 5px;
        font-weight: 600;
    }
    QLabel[changed="true"][approved="true"] {
        color: $accent;
        background: transparent;
        border-color: $accent;
    }
    QLabel[tone="ok"] {
        color: $ok;
        background: $ok_bg;
        border: 1px solid $ok_bg;
        border-radius: $badge_radius;
        padding: 2px 6px;
    }
    QLabel[tone="accent"], QLabel[tone="info"],
    QToolButton#writerLeaseChip[tone="accent"], QToolButton#writerLeaseChip[tone="info"] {
        color: $accent;
        background: $accent_bg;
        border: 1px solid $accent_bg;
        border-radius: $badge_radius;
        padding: 2px 6px;
    }
    QLabel[tone="write"] {
        color: $write_text;
        background: $write_soft;
        border: 1px solid $write_soft;
        border-radius: $badge_radius;
        padding: 2px 6px;
    }
    QLabel[tone="danger"], QToolButton#writerLeaseChip[tone="danger"] {
        color: $danger;
        background: $danger_bg;
        border: 1px solid $danger_bg;
        border-radius: $badge_radius;
        padding: 2px 6px;
    }
    QLabel[tone="neutral"], QLabel[tone="idle"] {
        color: $text2;
        background: $raised2;
        border: 1px solid $raised2;
        border-radius: $badge_radius;
        padding: 2px 6px;
    }
    QToolButton#writerLeaseChip[tone="neutral"] {
        color: $text2;
        background: transparent;
        border: 1px solid $line_strong;
        border-radius: $badge_radius;
        padding: 2px 8px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QToolButton#writerLeaseChip::menu-indicator {
        image: none;
        width: 0px;
    }
    QToolButton#writerLeaseChip:focus {
        border: 2px solid $focus;
    }
    QLabel[emphasis="solid"], QLabel[emphasis="outline"] {
        border: 1px solid transparent;
        border-radius: $badge_radius;
        min-height: 16px;
        padding: 2px 8px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel[tone="neutral"][emphasis="solid"] {
        color: $text2;
        background: $raised2;
        border-color: $raised2;
    }
    QLabel[tone="neutral"][emphasis="outline"] {
        color: $text2;
        background: transparent;
        border-color: $line_strong;
    }
    QLabel[tone="accent"][emphasis="solid"] {
        color: $accent;
        background: $accent_bg;
        border-color: $accent_bg;
    }
    QLabel[tone="accent"][emphasis="outline"] {
        color: $accent;
        background: transparent;
        border-color: $accent;
    }
    QLabel[tone="ok"][emphasis="solid"] {
        color: $ok;
        background: $ok_bg;
        border-color: $ok_bg;
    }
    QLabel[tone="ok"][emphasis="outline"] {
        color: $ok;
        background: transparent;
        border-color: $ok;
    }
    QLabel[tone="danger"][emphasis="solid"] {
        color: $danger;
        background: $danger_bg;
        border-color: $danger_bg;
    }
    QLabel[tone="danger"][emphasis="outline"] {
        color: $danger;
        background: transparent;
        border-color: $danger;
    }
    QPushButton {
        color: $text2;
        background: $raised;
        border: 1px solid $line_strong;
        border-radius: $control_radius;
        min-height: $pointer_min;
        padding: 6px 12px;
    }
    QPushButton[dangerAction="true"], QPushButton[kind="remove"] {
        color: $danger;
        background: transparent;
        border: 1px solid $danger;
    }
    QPushButton[dangerAction="true"]:hover, QPushButton[kind="remove"]:hover {
        color: $danger;
        background: $danger_bg;
        border-color: $danger;
    }
    QPushButton[setupAction="true"] {
        color: $accent;
        background: $accent_bg;
        border: 1px solid $accent;
    }
    QPushButton[setupAction="true"]:hover {
        color: $text;
        background: $raised2;
        border-color: $accent;
    }
    QPushButton::menu-indicator {
        image: url("$combo_arrow_path");
        subcontrol-origin: padding;
        subcontrol-position: right center;
        right: 4px;
        width: 10px;
        height: 7px;
    }
    QPushButton[menuButton="true"]::menu-indicator {
        image: none;
        width: 0px;
    }
    QToolButton[menuButton="true"] {
        color: $text2;
        background: $raised;
        border: 1px solid $line_strong;
        border-radius: $control_radius;
        min-height: $pointer_min;
        max-height: $pointer_min;
        padding: 6px 12px;
    }
    QToolButton[menuButton="true"]:hover {
        color: $text;
        background: $raised2;
        border-color: $line_strong;
    }
    QToolButton[menuButton="true"]:focus {
        color: $text;
        border: 2px solid $focus;
        padding: 5px 11px;
    }
    QToolButton[menuButton="true"]:disabled {
        color: $muted;
        background: $surface;
        border-color: $line;
    }
    QFrame#artworkSearchProgressPanel {
        background: $sunk;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#artworkSearchProgressTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#artworkSearchCandidateCount {
        color: $accent2;
        background: $accent_bg;
        border: 1px solid $accent_bg;
        border-radius: $badge_radius;
        padding: 2px 7px;
        font-weight: 600;
    }
    QLabel#artworkSearchElapsed {
        color: $text2;
        min-width: 28px;
    }
    QProgressBar#artworkSearchProgressBar {
        background: $raised;
        border: 0;
        border-radius: 2px;
    }
    QProgressBar#artworkSearchProgressBar::chunk {
        background: $accent;
        border-radius: 2px;
    }
    QFrame#artworkSearchStageRow {
        background: transparent;
        border: 0;
        border-radius: $control_radius;
    }
    QFrame#artworkSearchStageRow[stageState="active"] {
        background: $accent_bg;
    }
    QFrame#artworkSearchStageRow[stageState="failed"] {
        background: $danger_bg;
    }
    QFrame#artworkSearchStageRow[stageState="attention"] {
        background: $raised2;
    }
    QFrame#artworkSearchStageMarker {
        background: $muted;
        border: 0;
        border-radius: 4px;
    }
    QFrame#artworkSearchStageMarker[stageState="active"] {
        background: $accent;
    }
    QFrame#artworkSearchStageMarker[stageState="complete"] {
        background: $ok;
    }
    QFrame#artworkSearchStageMarker[stageState="failed"] {
        background: $danger;
    }
    QFrame#artworkSearchStageMarker[stageState="attention"] {
        background: $text2;
    }
    QLabel#artworkSearchStageNumber, QLabel#artworkSearchStageStatus {
        color: $text2;
        font-size: $font_caption;
    }
    QLabel#artworkSearchStageLabel {
        color: $text;
    }
    QLabel#artworkSearchLiveDetail {
        color: $text2;
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
        padding: 6px 8px;
    }
    QPushButton:hover {
        color: $text;
        background: $raised2;
        border-color: $line_strong;
    }
    QPushButton:focus {
        color: $text;
        border: 2px solid $focus;
        padding: 5px 11px;
    }
    QPushButton:pressed {
        background: $sunk;
    }
    QPushButton:disabled {
        color: $muted;
        background: $surface;
        border-color: $line;
    }
    QPushButton#scanButton, QPushButton#saveSettingsButton,
    QPushButton#approveProposalButton, QPushButton[kind="primary"] {
        color: $accent_ink;
        background: $accent;
        border-color: $accent2;
        font-weight: 600;
    }
    QPushButton#scanButton:hover, QPushButton#saveSettingsButton:hover,
    QPushButton#approveProposalButton:hover, QPushButton[kind="primary"]:hover {
        background: $accent2;
    }
    QPushButton[kind="quiet"] {
        color: $accent;
        background: transparent;
        border-color: transparent;
    }
    QPushButton[kind="quiet"]:hover {
        color: $accent;
        background: $accent_bg;
        border-color: $accent_bg;
    }
    /* One design for every row of filters (Activity, Albums, a Library drill-down). 0.9.10: it had
       gone with Review's old chips, and the chosen filter looked like the others. */
    QPushButton[filterChip="true"], QToolButton[filterChip="true"] {
        color: $text2;
        background: $raised;
        border: 1px solid $line_strong;
        border-radius: $badge_radius;
        padding: 3px 12px;
        min-height: 20px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QPushButton[filterChip="true"]:hover, QToolButton[filterChip="true"]:hover {
        color: $text;
        background: $raised2;
    }
    QPushButton[filterChip="true"]:checked, QToolButton[filterChip="true"]:checked {
        color: $accent;
        background: $accent_bg;
        border-color: $accent;
    }
    QPushButton[filterChip="true"]:focus, QToolButton[filterChip="true"]:focus {
        border: 2px solid $focus;
        padding: 2px 11px;
    }
    QToolButton[filterChip="true"]::menu-indicator {
        image: none;
        width: 0px;
    }
    QPushButton#applySelectedChangesButton,
    QPushButton#embedSelectedArtworkButton {
        color: $write_danger_text;
        background: $write_danger;
        border-color: $write_danger;
        font-weight: 600;
    }
    QPushButton#applySelectedChangesButton:hover,
    QPushButton#embedSelectedArtworkButton:hover {
        background: $write_danger_hover;
        border-color: $write_danger_hover;
    }
    QPushButton#undoFileChangesButton, QPushButton#undoArtworkButton {
        color: $write_danger_text;
        background: $write_danger;
        border-color: $write_danger;
        font-weight: 600;
    }
    QPushButton#undoFileChangesButton:hover, QPushButton#undoArtworkButton:hover {
        background: $write_danger_hover;
        border-color: $write_danger_hover;
    }
    QPushButton[planned="true"] {
        color: $muted;
        background: $surface;
        border: 1px dashed $line_strong;
    }
    QListWidget#namingPresetList {
        color: $text2;
        background: $sunk;
        border: 1px solid $line;
        border-radius: $control_radius;
        outline: 0;
    }
    QListWidget#namingPresetList::item {
        border-bottom: 1px solid $line;
        min-height: 40px;
        padding: 5px 8px;
    }
    QListWidget#namingPresetList::item:selected {
        color: $text;
        background: $accent_bg;
        border-left: 2px solid $accent;
    }
    QFrame#writeAuthorizationHeader {
        background: $write_soft;
        border: 2px solid $write_text;
        border-radius: $panel_radius;
    }
    QLabel#writeDialogTitle {
        color: $write_text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#writeOperationScope {
        color: $text;
        font-family: $family_mono;
        font-size: $font_mono;
    }
    QFrame#writeDialogSection {
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QLabel#writeDialogSectionTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#writeAuthorizationBoundary {
        color: $write_text;
        background: $write_soft;
        border: 1px solid $write_soft;
        border-radius: $control_radius;
        padding: 9px;
    }
    QPushButton[writeAction="true"], QPushButton[kind="write"] {
        color: $write_danger_text;
        background: $write_danger;
        border-color: $write_danger;
        font-weight: 600;
    }
    QPushButton[writeAction="true"]:hover, QPushButton[kind="write"]:hover {
        background: $write_danger_hover;
        border-color: $write_danger_hover;
    }
    QPushButton:pressed,
    QPushButton[dangerAction="true"]:pressed,
    QPushButton[writeAction="true"]:pressed,
    QPushButton[kind="primary"]:pressed,
    QPushButton[kind="write"]:pressed,
    QPushButton[kind="remove"]:pressed,
    QPushButton[kind="quiet"]:pressed,
    QPushButton#scanButton:pressed,
    QPushButton#saveSettingsButton:pressed,
    QPushButton#approveProposalButton:pressed,
    QPushButton#applySelectedChangesButton:pressed,
    QPushButton#embedSelectedArtworkButton:pressed,
    QFrame#pipelineRibbon QPushButton:pressed,
    QToolButton[menuButton="true"]:pressed {
        color: $text;
        background: $sunk;
        border-color: $line_strong;
        padding: 7px 11px 5px 13px;
    }
    QPushButton#scanButton:disabled, QPushButton#saveSettingsButton:disabled,
    QPushButton#approveProposalButton:disabled,
    QPushButton#applySelectedChangesButton:disabled,
    QPushButton#embedSelectedArtworkButton:disabled,
    QPushButton#undoFileChangesButton:disabled, QPushButton#undoArtworkButton:disabled,
    QPushButton#cancelScanButton:disabled, QPushButton#rejectProposalButton:disabled,
    QPushButton[writeAction="true"]:disabled, QPushButton[dangerAction="true"]:disabled,
    QPushButton[setupAction="true"]:disabled,
    QPushButton[kind="primary"]:disabled, QPushButton[kind="write"]:disabled,
    QPushButton[kind="remove"]:disabled, QPushButton[kind="quiet"]:disabled {
        color: $muted;
        background: $surface;
        border-color: $line;
    }
    QLabel#summaryCard {
        color: $text;
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
        padding: 12px 14px;
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QWidget#jobSurface {
        background: $sunk;
        border-top: 1px solid $line;
    }
    QWidget#jobStatusStrip {
        background: $surface;
        border-top: 1px solid $line;
        border-bottom: 1px solid $line;
    }
    QWidget#jobStatusStrip QLabel {
        background: transparent;
    }
    QLabel#jobStatusEyebrow {
        background: transparent;
        color: $accent;
        letter-spacing: 1px;
        padding-right: 10px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#scanStatusLabel {
        color: $text2;
        font-size: $font_caption;
    }
    QLabel#activityStripJobs {
        color: $text2;
        font-size: $font_caption;
        padding-right: 10px;
    }
    QLabel#activityStripJobs[running="true"] {
        color: $text;
    }
    QPushButton#activityStripButton {
        color: $text2;
        background: $raised;
        border-color: $line_strong;
        min-height: $pointer_min;
        padding: 5px 10px;
    }
    QPushButton#activityStripButton:hover {
        color: $text;
        background: $raised2;
        border-color: $line_strong;
    }
    QTableView#jobDrawerTable {
        background: $sunk;
        alternate-background-color: $surface;
        border-color: $line;
        border-radius: $control_radius;
    }
    QTableView {
        color: $text;
        background: $sunk;
        alternate-background-color: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
        gridline-color: transparent;
        selection-color: $text;
        selection-background-color: $accent_bg;
        /* 0.9.10: Tab leaves a table. Qt keeps it for the cells, and nobody got out again. */
        qproperty-tabKeyNavigation: false;
    }
    QTableWidget#reviewAlbumProposals, QTableWidget#reviewAlbumFields {
        background: $surface;
        alternate-background-color: $raised;
    }
    QFrame[albumReviewDetails="true"], QLabel[albumReviewCover="true"] {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QWidget#plexPlaylistEditor, QTableWidget#plexPlaylistOrder {
        background: $surface;
    }
    QTableWidget#plexPlaylistOrder {
        alternate-background-color: $raised;
    }
    QWidget#plexPlaylistWarning {
        background: $raised;
        border: 1px solid $line_strong;
        border-radius: $control_radius;
    }
    QWidget#plexPlaylistWarning QLabel {
        background: transparent;
    }
    QTableView::item {
        border-bottom: 1px solid $line;
        padding: 2px 7px;
    }
    QListView, QTreeView {
        selection-color: $text;
        selection-background-color: $accent_bg;
    }
    QTableView::item:selected, QListView::item:selected, QTreeView::item:selected {
        color: $text;
        background: $accent_bg;
    }
    QListWidget#artistImageResults {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QListWidget#artistImageResults::item {
        border: 1px solid $line;
        border-radius: $control_radius;
        background: $surface;
    }
    QListWidget#artistImageResults::item:selected {
        color: $text;
        border-color: $accent;
        background: $accent_bg;
    }
    QFrame#artistImageDetailPanel {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QLabel#artistImageComparison, QLabel#artistImageThumbnail {
        background: $raised;
        color: $text2;
        border-radius: $control_radius;
        padding: 3px;
    }
    QScrollArea#artistImageCredit, QWidget#artistImageCreditPanel {
        background: $surface;
    }
    QScrollArea#artistImageCredit {
        color: $text;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QComboBox QAbstractItemView::item:selected {
        color: $accent_ink;
        background: $accent;
    }
    QTableView QCheckBox[rowSelected="true"] {
        background: $accent_bg;
        border-left: 1px solid $accent;
    }
    QTableView QCheckBox[rowSelected="false"] {
        background: $sunk;
    }
    QTableView QCheckBox[alternateRow="true"][rowSelected="false"] {
        background: $surface;
    }
    QTableView QCheckBox[pipelineTone="progress"][rowSelected="false"],
    QTableView QCheckBox[pipelineTone="progress"][rowSelected="true"] {
        background: $accent_bg;
        border-left: 1px solid $accent;
    }
    QTableView QCheckBox[pipelineTone="success"][rowSelected="false"],
    QTableView QCheckBox[pipelineTone="success"][rowSelected="true"] {
        background: $ok_bg;
        border-left: 1px solid $ok;
    }
    QTableView QCheckBox[pipelineTone="attention"][rowSelected="false"],
    QTableView QCheckBox[pipelineTone="attention"][rowSelected="true"] {
        background: $raised2;
        border-left: 1px solid $line_strong;
    }
    QTableView QCheckBox[pipelineTone="failure"][rowSelected="false"],
    QTableView QCheckBox[pipelineTone="failure"][rowSelected="true"] {
        background: $danger_bg;
        border-left: 1px solid $danger;
    }
    QTableView QCheckBox {
        color: $text;
        spacing: 7px;
        padding: 0 7px 0 4px;
    }
    QTableView:focus {
        border: 2px solid $focus;
    }
    QFrame#emptyState {
        background: transparent;
        border: 0;
    }
    QFrame#emptyState QLabel#emptyStateText {
        color: $text2;
        background: transparent;
        font-family: $family_text;
        font-size: $font_body;
    }
    QFrame#emptyState QLabel#emptyStateTitle {
        color: $text;
        background: transparent;
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QHeaderView::section {
        color: $muted;
        background: $raised;
        border: 0;
        border-right: 1px solid $line;
        border-bottom: 1px solid $line;
        padding: 5px 7px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
        color: $text;
        background: $sunk;
        border: 1px solid $line_strong;
        border-radius: $control_radius;
        min-height: $pointer_min;
        padding: 5px 8px;
        selection-background-color: $accent;
        selection-color: $accent_ink;
    }
    QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
        border: 2px solid $focus;
        padding: 4px 7px;
    }
    QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
        color: $muted;
        background: $surface;
        border: 1px dashed $line_strong;
    }
    QComboBox::down-arrow:disabled {
        image: none;
    }
    QLineEdit[invalid="true"], QSpinBox[invalid="true"], QComboBox[invalid="true"] {
        color: $text;
        background: $danger_bg;
        border: 2px solid $danger;
    }
    QSpinBox::up-button, QDoubleSpinBox::up-button,
    QSpinBox::down-button, QDoubleSpinBox::down-button {
        width: $pointer_min;
        border-left: 1px solid $line_strong;
        background: $raised;
    }
    QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
    QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
        background: $raised2;
    }
    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
        image: url("$spin_up_path");
        width: 10px;
        height: 7px;
    }
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
        image: url("$combo_arrow_path");
        width: 10px;
        height: 7px;
    }
    QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled,
    QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {
        image: none;
    }
    QComboBox::drop-down {
        border: 0;
        width: $pointer_min;
    }
    QComboBox::down-arrow {
        image: url("$combo_arrow_path");
        width: 12px;
        height: 8px;
    }
    QCheckBox {
        spacing: 8px;
        color: $text2;
        min-height: $pointer_min;
    }
    QCheckBox[typeStyle="bodyStrong"] {
        color: $text;
        font-weight: 600;
    }
    QCheckBox::indicator {
        width: 18px;
        height: 18px;
        border: 1px solid $line_strong;
        border-radius: 4px;
        background: $sunk;
    }
    QCheckBox::indicator:checked {
        background: $accent;
        border-color: $accent2;
        image: url("$check_path");
    }
    QCheckBox::indicator:indeterminate {
        background: $accent_bg;
        border-color: $accent;
    }
    QCheckBox::indicator:disabled {
        background: $surface;
        border-color: $line;
    }
    QCheckBox::indicator:checked:disabled {
        background: $muted;
        border-color: $muted;
    }
    /* 0.9.9: the boxes in tables and lists. Their edge has the colour of muted text: it stands
       out from every row, chosen or not (at least 3 to 1). */
    QAbstractItemView::indicator {
        width: 16px;
        height: 16px;
        border: 1px solid $muted;
        border-radius: 4px;
        background: $sunk;
    }
    QAbstractItemView::indicator:checked {
        background: $accent;
        border-color: $accent2;
        image: url("$check_path");
    }
    QAbstractItemView::indicator:indeterminate {
        background: $accent_bg;
        border-color: $accent;
    }
    QAbstractItemView::indicator:disabled {
        background: $surface;
        border-color: $line;
    }
    QAbstractItemView::indicator:checked:disabled {
        background: $muted;
        border-color: $muted;
    }
    QRadioButton {
        spacing: 8px;
        color: $text2;
        min-height: $pointer_min;
    }
    QRadioButton::indicator {
        width: 18px;
        height: 18px;
        border: 1px solid $line_strong;
        border-radius: 9px;
        background: $sunk;
    }
    QRadioButton::indicator:checked {
        background: $accent;
        border-color: $accent2;
        image: url("$radio_path");
    }
    QTabWidget::pane {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
        top: -1px;
    }
    QTabBar::tab {
        color: $muted;
        background: transparent;
        border: 0;
        border-bottom: 2px solid transparent;
        min-height: $pointer_min;
        padding: 9px 13px;
    }
    QTabBar::tab:hover {
        color: $text2;
    }
    QTabBar::tab:selected {
        color: $text;
        border-bottom-color: $accent;
    }
    QTabWidget#settingsTabs::pane {
        background: $surface;
        border: 1px solid $line;
        border-radius: 8px;
        top: -1px;
    }
    QTabBar#settingsTabBar {
        background: transparent;
    }
    QTabBar#settingsTabBar::tab {
        color: $muted;
        background: qlineargradient(
            x1: 0, y1: 0, x2: 0, y2: 1,
            stop: 0 $raised2, stop: 1 $sunk
        );
        border: 1px solid $line;
        border-bottom-color: $line;
        border-top-left-radius: $control_radius;
        border-top-right-radius: $control_radius;
        min-height: $pointer_min;
        margin-right: 4px;
        padding: 8px 13px;
    }
    QTabBar#settingsTabBar::tab:hover:!selected {
        color: $text2;
        background: $raised2;
        border-color: $accent2;
    }
    QTabBar#settingsTabBar::tab:selected {
        color: $text;
        background: $surface;
        border-color: $accent2;
        border-bottom-color: $surface;
        padding-top: 7px;
        padding-bottom: 10px;
    }
    QLineEdit#settingsSearchEdit {
        background: $raised;
        border-color: $line_strong;
        min-height: 30px;
        padding-left: 7px;
    }
    QLineEdit#settingsSearchEdit:focus {
        background: $sunk;
        border: 2px solid $focus;
        padding-left: 6px;
    }
    QLabel#settingsSearchStatus {
        color: $muted;
        padding: 0 4px;
    }
    QListWidget#settingsSearchResults {
        color: $text2;
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
        padding: 4px;
        outline: 0;
    }
    QListWidget#settingsSearchResults::item {
        border: 1px solid transparent;
        border-radius: $control_radius;
        min-height: $pointer_min;
        padding: 6px 10px;
    }
    QListWidget#settingsSearchResults::item:hover {
        color: $text;
        background: $raised2;
        border-color: $line_strong;
    }
    QListWidget#settingsSearchResults::item:selected {
        color: $text;
        background: $accent_bg;
        border-color: $accent;
    }
    QProgressBar {
        color: $text2;
        border: 1px solid $line;
        border-radius: $key_radius;
        text-align: center;
        background: $sunk;
    }
    QProgressBar::chunk {
        background: $accent;
        border-radius: 4px;
    }
    QLabel#jobProgressReadout {
        color: $text;
        background: $sunk;
        border: 1px solid $line;
        border-radius: $control_radius;
        padding: 3px 7px;
        font-family: $family_mono;
        font-size: $font_key;
        font-weight: 600;
    }
    QScrollBar:vertical {
        background: $scroll_track;
        width: 13px;
        margin: 0;
    }
    QScrollBar::handle:vertical {
        background: $scroll_thumb;
        min-height: 30px;
        border: 2px solid $scroll_track;
        border-radius: $key_radius;
    }
    QScrollBar::handle:vertical:hover, QScrollBar::handle:vertical:pressed {
        background: $scroll_thumb_hover;
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
        background: $scroll_track;
    }
    QScrollBar:horizontal {
        background: $scroll_track;
        height: 13px;
        margin: 0;
    }
    QScrollBar::handle:horizontal {
        background: $scroll_thumb;
        min-width: 30px;
        border: 2px solid $scroll_track;
        border-radius: $key_radius;
    }
    QScrollBar::handle:horizontal:hover, QScrollBar::handle:horizontal:pressed {
        background: $scroll_thumb_hover;
    }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
        width: 0;
    }
    QSplitter::handle {
        background: $line;
        width: 6px;
        height: 6px;
    }
    QSplitter::handle:hover, QSplitter::handle:pressed {
        background: $accent;
    }
    QLabel[dotBefore="true"] {
        padding-left: 13px;
    }
    QLabel[readOnlyStatus="true"] {
        color: $text2;
        background: transparent;
        border: 0;
        padding: 3px 0;
    }
    QFrame#requiredSafetyPolicies {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#safetyPolicyIcon {
        background: $accent_bg;
        border: 1px solid $accent_bg;
        border-radius: $control_radius;
        padding: 5px;
    }
    QLabel#safetyPolicyHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#safetyPolicySummary {
        color: $muted;
        padding: 8px 0 10px 34px;
    }
    QFrame#safetyPolicyRow {
        background: transparent;
        border: 0;
        border-top: 1px solid $line;
    }
    QLabel#safetyPolicyMarker {
        background: $ok;
        border: 0;
        border-radius: 4px;
        margin-top: 5px;
    }
    QLabel#safetyPolicyTitle {
        color: $text2;
        font-weight: 600;
    }
    QLabel#safetyPolicyDetail {
        color: $muted;
    }
    QFrame#requiredSafetyPolicies QLabel[readOnlyStatus="true"] {
        color: $ok;
        background: $ok_bg;
        border: 1px solid $ok_bg;
        border-radius: $control_radius;
        padding: 4px 8px;
    }
    QPushButton#documentationLinkButton {
        background: transparent;
        border: 1px solid $line_strong;
        border-radius: $control_radius;
        padding: 3px;
    }
    QPushButton#documentationLinkButton:hover {
        background: $raised2;
        border-color: $accent;
    }
    QPushButton[settingInfo="true"] {
        background: transparent;
        border: 1px solid transparent;
        border-radius: 13px;
        padding: 0px;
        min-height: 0px;
    }
    QPushButton[settingInfo="true"]:hover {
        background: $raised2;
        border-color: $accent;
    }
    QPushButton[settingInfo="true"]:focus {
        border: 2px solid $focus;
    }
    QPushButton[settingInfo="true"]:pressed {
        background: $sunk;
        padding: 1px 0px 0px 1px;
    }
    QLabel#documentationTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#documentationShortcutHint, QLabel#documentationParagraph {
        color: $text2;
    }
    QFrame#documentationContentsPanel {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#documentationContentsLabel {
        color: $text;
        font-weight: 600;
        padding: 4px 6px;
    }
    QLabel#documentationContentsEmpty {
        color: $muted;
        padding: 4px 6px;
    }
    QTreeWidget#documentationContents {
        background: transparent;
        border: 2px solid transparent;
        border-radius: $control_radius;
        show-decoration-selected: 0;
    }
    QTreeWidget#documentationContents:focus {
        border: 2px solid $focus;
    }
    QTreeWidget#documentationContents::item {
        color: $text2;
        min-height: 24px;
        padding: 2px 6px;
        border: 1px solid transparent;
        border-radius: $control_radius;
    }
    QTreeWidget#documentationContents::item:hover {
        background: $raised;
    }
    QTreeWidget#documentationContents::item:selected {
        color: $text;
        background: $raised2;
        border-color: $accent;
    }
    QScrollArea#documentationScroll {
        background: transparent;
        border: 0;
    }
    QWidget#documentationContent, QWidget#documentationBody,
    QLabel#documentationSummary, QLabel#documentationParagraph {
        background: transparent;
        border: 0;
    }
    QFrame#documentationSection {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#documentationSectionTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#documentationSummary {
        color: $text;
        font-weight: 600;
    }
    QPushButton#documentationWorkspaceLink {
        color: $accent;
        background: transparent;
        border-color: $accent;
    }
    QFrame#documentationSection QWidget {
        background: transparent;
    }
    QFrame#documentationSection QLabel#documentationHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QFrame#documentationSection QFrame#documentationRelated {
        border: 0;
        border-top: 1px solid $line;
    }
    QFrame#documentationSection QLabel#documentationRelatedGroupTitle {
        color: $muted;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#documentationSection QPushButton#documentationRelatedCard {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
        min-height: 50px;
        padding: 0;
    }
    QFrame#documentationSection QPushButton#documentationRelatedCard:hover {
        border-color: $accent;
    }
    QFrame#documentationSection QPushButton#documentationRelatedCard:focus {
        border: 2px solid $focus;
    }
    QFrame#documentationSection QLabel#documentationRelatedIcon {
        background: $raised2;
        border-radius: $control_radius;
    }
    QFrame#documentationSection QLabel#documentationRelatedTitle {
        color: $text;
        font-weight: 600;
    }
    QFrame#documentationSection QLabel#documentationRelatedSummary {
        color: $muted;
        font-size: $font_caption;
        font-weight: 400;
    }
    QFrame#documentationSection QPushButton#documentationRelatedWord {
        background: $raised;
        border: 1px solid $line;
        border-radius: $badge_radius;
        padding: 2px 8px;
    }
    QFrame#documentationSection QPushButton#documentationRelatedWord:hover {
        border-color: $accent;
    }
    QFrame#documentationSection QPushButton#documentationRelatedWord:focus {
        border: 2px solid $focus;
    }
    QFrame#documentationSection QPushButton#documentationRelatedPrevious,
    QFrame#documentationSection QPushButton#documentationRelatedNext {
        min-height: 30px;
        padding: 0;
    }
    QFrame#documentationSection QPushButton#documentationRelatedNext {
        background: $accent;
        border: 1px solid $accent2;
    }
    QFrame#documentationSection QPushButton#documentationRelatedNext:hover,
    QFrame#documentationSection QPushButton#documentationRelatedNext:pressed {
        background: $accent2;
    }
    QFrame#documentationSection QPushButton#documentationRelatedNext:focus {
        border: 2px solid $focus;
    }
    QFrame#documentationSection QLabel#documentationRelatedNextTitle {
        color: $accent_ink;
        font-weight: 600;
    }
    QFrame#documentationSection QLabel#documentationListMarker {
        color: $accent;
        font-weight: 600;
    }
    QFrame#documentationSection QLabel#documentationListMarker[level="1"] {
        color: $muted;
    }
    QFrame#documentationSection QLabel#documentationListText,
    QFrame#documentationSection QLabel#documentationCalloutText {
        color: $text2;
    }
    QFrame#documentationSection QFrame#documentationTable {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QFrame#documentationSection QLabel#documentationTableHeader {
        color: $text;
        background: $raised2;
        font-weight: 600;
        padding: 6px 10px;
        border-bottom: 1px solid $line;
    }
    QFrame#documentationSection QLabel#documentationTableCell {
        color: $text2;
        padding: 6px 10px;
        border-bottom: 1px solid $line;
    }
    QFrame#documentationSection QLabel#documentationTableCell[stripe="true"] {
        background: $raised;
    }
    QFrame#documentationSection QLabel#documentationTableCell[lastRow="true"] {
        border-bottom: 0;
    }
    QFrame#documentationSection QLabel#documentationCaption,
    QDialog#documentationDiagramDialog QLabel#documentationDiagramCaption {
        color: $muted;
        background: transparent;
    }
    QFrame#documentationSection QFrame#documentationCallout {
        background: $accent_bg;
        border: 1px solid $accent_bg;
        border-left: 3px solid $accent;
        border-radius: $control_radius;
    }
    QFrame#documentationSection QFrame#documentationCallout[tone="safety"] {
        background: $ok_bg;
        border: 1px solid $ok_bg;
        border-left: 3px solid $ok;
    }
    QFrame#documentationSection QFrame#documentationCallout[tone="warning"] {
        background: $danger_bg;
        border: 1px solid $danger_bg;
        border-left: 3px solid $danger;
    }
    QFrame#documentationSection QFrame#documentationCallout[tone="tip"] {
        background: $raised2;
        border: 1px solid $raised2;
        border-left: 3px solid $muted;
    }
    QFrame#documentationSection QLabel#documentationCalloutTitle {
        color: $text;
        font-weight: 600;
        background: transparent;
        border: 0;
        padding: 0;
    }
    QFrame#documentationSection QLabel#documentationCalloutIcon {
        color: $accent;
        background: transparent;
        border: 0;
        padding: 0;
    }
    QFrame#documentationSection QLabel#documentationCalloutIcon[tone="safety"] {
        color: $ok;
    }
    QFrame#documentationSection QLabel#documentationCalloutIcon[tone="warning"] {
        color: $danger;
    }
    QFrame#documentationSection QLabel#documentationCalloutIcon[tone="tip"] {
        color: $text2;
    }
    QFrame#documentationSection QFrame#documentationCode {
        background: $raised2;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QFrame#documentationSection QLabel#documentationCodeLanguage {
        color: $muted;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame#documentationSection QPushButton#documentationCodeCopy {
        color: $accent2;
        background: transparent;
        border: 1px solid transparent;
        border-radius: $control_radius;
        padding: 2px 10px;
        font-weight: 600;
    }
    QFrame#documentationSection QPushButton#documentationCodeCopy:hover {
        color: $text;
        border-color: $accent;
    }
    QFrame#documentationSection QPushButton#documentationCodeCopy:focus {
        border: 2px solid $focus;
    }
    QFrame#documentationSection QTextEdit#documentationCodeText {
        color: $text;
        background: transparent;
        border: 0;
        font-family: $family_mono;
        font-size: $font_mono;
        selection-color: $accent_ink;
        selection-background-color: $accent;
    }
    QFrame#documentationSection QFrame#documentationDisclosure {
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QFrame#documentationSection QLabel#documentationDisclosureTitle {
        color: $text;
        font-weight: 600;
    }
    QFrame#documentationSection QLabel#documentationDisclosureSummary {
        color: $text2;
        font-style: italic;
    }
    QFrame#documentationSection QToolButton#documentationCollapsibleToggle {
        background: transparent;
        border: 1px solid transparent;
        border-radius: $control_radius;
        padding: 0px;
    }
    QFrame#documentationSection QToolButton#documentationCollapsibleToggle:hover {
        background: $raised2;
        border-color: $line;
    }
    QFrame#documentationSection QToolButton#documentationCollapsibleToggle:focus {
        border: 2px solid $focus;
    }
    QFrame#documentationSection QLabel#documentationSettingsLinksTitle {
        color: $muted;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame#documentationSection QPushButton#documentationSettingsLink {
        color: $accent2;
        background: $accent_bg;
        border: 1px solid $accent_bg;
        border-radius: 12px;
        padding: 4px 11px;
        font-weight: 600;
    }
    QFrame#documentationSection QPushButton#documentationSettingsLink:hover {
        color: $text;
        border-color: $accent;
    }
    QFrame#documentationSection QPushButton#documentationSettingsLink:focus {
        border: 2px solid $focus;
    }
    QToolTip {
        color: $text;
        background: $raised2;
        border: 1px solid $line_strong;
        padding: 6px;
    }
    QMenu {
        color: $text;
        background: $raised;
        border: 1px solid $line_strong;
        padding: 4px;
    }
    QMenu::item {
        color: $text;
        background: transparent;
        border: 0;
        border-radius: $control_radius;
        padding: 6px 28px 6px 10px;
    }
    QMenu::item:selected {
        color: $accent_ink;
        background: $accent;
    }
    QMenu::item:disabled {
        color: $muted;
        background: transparent;
    }
    QMenu::item:disabled:selected {
        color: $text2;
        background: $raised2;
    }
    QMenu::separator {
        height: 1px;
        background: $line_strong;
        margin: 4px 8px;
    }
    QComboBox QAbstractItemView {
        color: $text;
        background: $raised;
        border: 1px solid $line_strong;
        outline: 0;
        selection-color: $accent_ink;
        selection-background-color: $accent;
    }
    QLabel#legendSectionTitle {
        color: $muted;
        padding-top: 8px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    """
)


def text_size_factor(font_size: str) -> float:
    """The factor one saved Text size (``font_size``) multiplies every style and row by."""

    try:
        return TEXT_SIZE_FACTORS[font_size]
    except KeyError as exc:
        raise ValueError(f"Unsupported font size: {font_size}") from exc


def type_sizes(font_size: str = "medium") -> dict[str, float]:
    """Every type style in points at one Text size (Medium: 22, 13, 10, 9, 8.5, 8.5, 8.5)."""

    factor = text_size_factor(font_size)
    return {style: round(points * factor, 2) for style, points in TYPE_SCALE.items()}


def table_row_height(font_size: str = "medium", row_height_mode: str = "standard") -> int:
    """The height of every table and list row: the Row height (``table_row_height_mode``) at
    Medium text times the Text size factor, rounded up so larger text never clips, and never
    below the 24 px pointer target (28 px at Medium text and Standard rows)."""

    factor = text_size_factor(font_size)
    try:
        base = ROW_HEIGHT_MODES[row_height_mode]
    except KeyError as exc:
        raise ValueError(f"Unsupported row height: {row_height_mode}") from exc
    return max(MINIMUM_ROW_HEIGHT, math.ceil(round(base * factor, 6)))


def resolve_theme(theme: str, *, windows_dark: bool | None = None) -> str:
    """The token theme a saved theme shows.

    ``system`` (Follow Windows) is Midnight while Windows uses dark mode and Daylight while it
    uses light mode; when the scheme is unknown (``windows_dark`` is ``None``: an older Windows,
    another platform) it is Midnight, the palette the workbench was designed in.
    """

    if theme == "system":
        return "light" if windows_dark is False else "midnight"
    if theme not in THEME_TOKENS:
        raise ValueError(f"Unsupported theme: {theme}")
    return theme


def stylesheet_for_theme(
    theme: str, font_size: str = "medium", *, windows_dark: bool | None = None
) -> str:
    """Return the token-generated stylesheet of one theme at one Text size.

    ``system`` resolves with :func:`resolve_theme`; both themes share one template, so they
    style exactly the same selectors.
    """

    from beatneat.ui.inbox_styles import inbox_stylesheet
    from beatneat.ui.sound_styles import sound_stylesheet

    sizes = type_sizes(font_size)
    shown = resolve_theme(theme, windows_dark=windows_dark)
    tokens = {
        **THEME_TOKENS[shown],
        **{f"font_{style}": f"{points:g}pt" for style, points in sizes.items()},
        "family_display": _family_list(DISPLAY_FAMILIES, "sans-serif"),
        "family_text": _family_list(TEXT_FAMILIES, "sans-serif"),
        "family_mono": _family_list(MONO_FAMILIES, "monospace"),
        "combo_arrow_path": (_ICONS / "chevron-down.svg").as_posix(),
        # 0.8.36 (part RD, V-03): the spin boxes' arrows, the check box's tick and the radio
        # button's dot (in ``on-accent`` of the theme shown).
        "spin_up_path": (_ICONS / "chevron-up.svg").as_posix(),
        "check_path": (_ICONS / f"check-{shown}.svg").as_posix(),
        "radio_path": (_ICONS / f"radio-{shown}.svg").as_posix(),
    }
    # 0.8.4: Home, the completion messages and the rail's count chips (ui/shell_styles.py); Help,
    # the tour and the first-run setup (ui/guidance_theme.py). 0.8.5: Review and the write
    # confirmation (ui/review_theme.py). 0.8.6: the charts, Home's library health and Analytics
    # (ui/analytics_styles.py). 0.8.9: Activity and Tools (ui/activity_tools_styles.py).
    # The Settings workspace's groups, profile card and save bar (ui/settings_styles.py).
    return (
        _STYLESHEET.substitute(tokens).strip()
        + "\n"
        + shell_stylesheet(tokens)
        # 0.8.59: Home's Your decisions and Recent activity cards (ui/home_cards_styles.py).
        + home_cards_stylesheet(tokens)
        + guidance_stylesheet(tokens)
        + review_stylesheet(tokens)
        + analytics_stylesheet(tokens)
        # 0.8.62: Analytics' Genres over time section (ui/genres_time_style.py).
        + genres_time_stylesheet(tokens)
        # 0.8.10: the Library and Duplicates workspaces (ui/library_theme.py).
        + library_stylesheet(tokens)
        # The Library's Albums view and Home's albums line (ui/albums_styles.py).
        + albums_stylesheet(tokens)
        + activity_tools_stylesheet(tokens)
        # 0.9.9: the redesigned tool pages (ui/tool_page_styles.py).
        + tool_page_stylesheet(tokens)
        # 0.9.11: the Sound workshop's goals and steps (ui/sound_styles.py).
        + sound_stylesheet(tokens)
        + settings_stylesheet(tokens)
        # 0.9.13: the Inbox pages and their dialogs (ui/inbox_styles.py).
        + inbox_stylesheet(tokens)
    )


def app_stylesheet() -> str:
    """Return the default Midnight design-target stylesheet."""

    return stylesheet_for_theme("midnight")
