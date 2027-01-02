"""Settings workspace presentation separated from application behavior.

The category rail is on the left below the starting-profile card. Search is above the centre
pane. Each category has section cards with essentials and a fold for advanced settings.
The rows themselves are built by the forms of the former tabs (``SettingsTabFactories``); the
workspace moves each row into its group by the one layout table (``ui/settings_rehome.py``), so
every control keeps its object name, signals and owner. A setting row has an info button where
its explanation adds something the row cannot show (0.8.61: a row whose explanation adds only
its default shows the default as a chip instead); F1 on any setting opens its explanation in the
Help panel.

Changing a value never saves by itself: the save bar at the bottom lists each unsaved change,
old value to new, with Discard and Save (the window computes the changes, ``show_pending``).
The profile card shows the chosen starting profile and how many settings differ from it; each
of them is marked "Changed from profile" with a Reset (``show_profile_state``).
"""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from functools import partial
from itertools import pairwise
from pathlib import Path
from typing import Any, ClassVar, cast

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QFontMetrics,
    QHideEvent,
    QKeyEvent,
    QKeySequence,
    QResizeEvent,
    QShortcut,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QStyle,
    QStyleOptionComboBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from beatneat.application.settings_presets import SETTINGS_PRESETS
from beatneat.config import UserSettings
from beatneat.ui import messages_settings as places
from beatneat.ui import messages_settings_overviews as overview_words
from beatneat.ui import messages_write_safety
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import (
    _theme_tokens,
    add_line_edit_icon,
    decorate_action_buttons,
    reach_clear_button,
)
from beatneat.ui.deferred_layout import deferred_layout_timer, settle_layout_requests
from beatneat.ui.documentation_business_logic import (
    SETTINGS_BY_FIELD,
    SETTINGS_REFERENCE,
    SettingReference,
)
from beatneat.ui.documentation_model import SETTINGS_TAB_KEYS
from beatneat.ui.documentation_workspace import DocumentationLinkButton
from beatneat.ui.layout_items import form_row_minimum, form_row_widget, nested_layouts
from beatneat.ui.menu_list import font_points
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.setting_details.model import SettingOption
from beatneat.ui.setting_details.render import details_plain
from beatneat.ui.setting_info import (
    CHOICE_BULLETS_MAX,
    CHOICES_IN_HEADING_PROPERTY,
    SETTINGS_INFO_HINT,
    SettingDetailsDialog,
    SettingInfoButton,
    describe_control,
    install_setting_info,
    last_tab_target,
    setting_info_steps,
    show_choice_value_in_tooltip,
)
from beatneat.ui.settings_captions import (
    advanced_caption,
    field_caption,
    group_caption,
    section_caption,
)
from beatneat.ui.settings_category_rail import (
    _ATTENTION_ROLE,
    _COUNT_ROLE,
    _PENDING_ROLE,
    CategoryRailDelegate,
    category_icon,
)
from beatneat.ui.settings_columns import (
    ColumnDivider,
    cap_control,
    clamp_share,
    column_width,
    control_minimum,
    fitted_share,
    valid_share,
)
from beatneat.ui.settings_deferred import DeferredSettingsRows
from beatneat.ui.settings_inspector import SettingInspector
from beatneat.ui.settings_layout import (
    ADVANCED,
    ESSENTIAL,
    GROUP_KEYS,
    GROUPS_BY_KEY,
    PLACEMENTS,
    SETTINGS_GROUPS,
    WORKSPACE_FIELDS,
    SettingPlacement,
    SettingsGroup,
    SettingsSubgroup,
    former_location,
    group_settings,
    placement,
    subgroup_of,
    subgroup_path,
)
from beatneat.ui.settings_lists import SettingsList
from beatneat.ui.settings_marks import NAMED_PROFILE_CHANGE, PendingChange, ProfileMark
from beatneat.ui.settings_overviews import OVERVIEWS
from beatneat.ui.settings_overviews.panel import OverviewPanel
from beatneat.ui.settings_overviews.row import Row
from beatneat.ui.settings_places import add_section_guidance
from beatneat.ui.settings_rehome import SourceRow, arrange, collect_rows, ordered, take_row
from beatneat.ui.settings_row_label import (
    ROW_DESCRIPTION_PROPERTY,
    SettingsRowLabel,
    branch_depth,
    set_branch_depth,
)
from beatneat.ui.settings_row_traits import (
    DEPENDENT_SETTINGS,
    GATED_BY,
    SUBGROUP_GATES,
    gate_parents,
)
from beatneat.ui.settings_search import (
    LINE_ROLE,
    SNIPPET_ROLE,
    SettingsSearchResultDelegate,
    matching_sentence,
)
from beatneat.ui.settings_subgroups import (
    STATUS_TILES,
    GateBinder,
    GateHint,
    GroupHeader,
    NoteBox,
    PanelForm,
    StatusStrip,
    StatusTile,
    SubgroupHeading,
    shared_choice_lines,
)

# 0.7.67: extra words the Settings search finds a control by (another name for the setting, its
# former label), set with ``set_search_terms``. A query that is one of them, or a phrase of the
# topic or the control's own label, ranks the control first.
SEARCH_TERMS_PROPERTY = "settingsSearchTerms"
# How many unsaved changes the save bar names on its one line before "and N more".
_PREVIEW_CHANGES = 3
# 0.8.26: the narrowest a long choice box gets, in average characters (its arrow comes on top):
# beside Help it gives up width (its words clipped, its list still full width) before the group
# needs a sideways scroll bar; with room it keeps the width of its longest choice.
COMBO_SHRINK_CHARACTERS = 14
# 0.8.x (unreleased, part U): below this width the workspace takes its narrow layout: the profile
# card becomes one row and the group list a one-line Group choice box, both above the group, so
# the group has the workspace's whole width (at the minimum window width with Help open the
# workspace is about 480 px, and the group beside the left column had 186). 1366 px with Help
# open (about 767 px) takes it too.
NARROW_WIDTH = 880
# The narrow layout is taken below the wide groups' need only up to this width (Large text at
# the minimum window width needs 888 px; a far wider measure, Qt's fallback fonts without the
# bundled ones, keeps the wide layout from 900 px on).
NARROW_WIDTH_MAX = 900
# 0.9.13: the main menu gets narrow by itself in a small window, so Settings has a width there
# that it had only in larger windows before. At larger text the widest groups (Plugins, Plex)
# need more room beside the left column: from this text size in points, this width.
NARROW_WIDTH_LARGER_TEXT = ((11.5, 1110), (10.5, 1040))
# Qt's largest widget size (QWIDGETSIZE_MAX): no fixed width.
_WIDGET_SIZE_MAX = 16_777_215
# In a 1920 window the detail/editor pane fits next to the form. At 1366 it opens as a sheet.
_INSPECTOR_SIDE_WIDTH = 1280
_INSPECTOR_WIDTH = 420
# In the narrow layout a row of controls wider than this (a row of buttons, a policy line) puts
# them one under the other: less than a group's width at the minimum window width, Large text.
NARROW_ROW_WIDTH = 260
# A group page's margins (left, top, right, bottom), and the narrow layout's.
_PAGE_MARGINS = (0, 4, 0, 20)
_NARROW_PAGE_MARGINS = (0, 4, 0, 16)
# 0.8.60: the note rows whose text shows as bullet lines (``settings_subgroups.NoteBox``).
NOTE_ROWS = frozenset(
    {
        "@providerPrivacyNote",
        "@namingWritePolicyNote",
        "@plexMetadataPolicyStatus",
        "@libraryWritePolicyNote",
    }
)


def set_search_terms(widget: QWidget, *terms: str) -> None:
    """Let the Settings search find ``widget`` by ``terms`` too (each also ranks it first)."""

    widget.setProperty(SEARCH_TERMS_PROPERTY, [term for term in terms if term.strip()])


def _search_terms(widget: QWidget) -> list[str]:
    value = widget.property(SEARCH_TERMS_PROPERTY)
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [str(term) for term in value if str(term).strip()]
    return []


def _camel(*parts: str) -> str:
    words = [word for part in parts for word in part.split("_") if word]
    return words[0] + "".join(word[:1].upper() + word[1:] for word in words[1:])


def group_page_name(group: str) -> str:
    """The object name of a group's page ("albumsSettingsGroup")."""

    return _camel(group, "settings_group")


def section_form_name(group: str, section: str, *, advanced: bool = False) -> str:
    """The object name of a section's form ("albumsSinglesSettings", "...AdvancedSettings")."""

    return _camel(group, section, "advanced_settings" if advanced else "settings")


def advanced_toggle_name(group: str, section: str) -> str:
    return _camel(group, section, "advanced_toggle")


@dataclass(frozen=True, slots=True)
class SettingsCallbacks:
    """Controller operations used by the Settings presentation shell."""

    show_documentation: Callable[[str], None]
    save_settings: Callable[[], None]
    # 0.8.4 (part D): an info button opens its explanation in the Help panel; without this
    # callback it opens the details window.
    show_setting_details: Callable[[SettingInfoButton], None] | None = None
    # The save bar's Discard: put every control back to the saved settings.
    discard_settings: Callable[[], None] | None = None
    # The profile card: a profile chosen (its key), and Reset of settings (their keys; all the
    # changed ones from the card).
    change_profile: Callable[[str], None] | None = None
    reset_to_profile: Callable[[tuple[str, ...]], None] | None = None
    # Always show advanced switched by the user (saved at once by the window).
    show_advanced_changed: Callable[[bool], None] | None = None
    open_named_profiles: Callable[[], None] | None = None
    read_named_baseline: Callable[[], None] | None = None
    # 0.8.61: a setting's explanation in Help, as F1 on its control opens it, for a related
    # setting whose row has no info button (its references and its control).
    show_setting_help: Callable[[tuple[SettingReference, ...], QWidget], None] | None = None
    save_pins: Callable[[tuple[str, ...]], bool] | None = None
    refresh_comparison: Callable[[], None] | None = None
    try_rules: Callable[[], None] | None = None
    explain_songs: Callable[[], None] | None = None


@dataclass(frozen=True, slots=True)
class SettingsTabFactories:
    """Behavior-owning form factories retained by the controller during extraction.

    Each builds one former tab's form; the workspace moves its rows into the Settings groups.
    """

    library: Callable[[], QWidget]
    fingerprinting: Callable[[], QWidget]
    providers: Callable[[], QWidget]
    naming: Callable[[], QWidget]
    artwork: Callable[[], QWidget]
    safety: Callable[[], QWidget]
    appearance_diagnostics: Callable[[], QWidget]
    integrations: Callable[[], QWidget] = QWidget


@dataclass(frozen=True, slots=True)
class _SettingsSearchEntry:
    section: str
    topic: str
    # The group the entry's row is in (-1: the workspace's header or profile card).
    group_index: int
    advanced: bool
    target: QWidget | None
    searchable_text: str
    description: str
    # The topic, the control's own label and its search terms, one per line: a query found as
    # a phrase in them ranks the entry before entries that only mention its words.
    title_text: str = ""
    # 0.7.71: the informational of the row's settings (ui/setting_info.py). A query found only
    # there ranks the entry after the entries its topic, label, choices or help text match.
    details_text: str = ""
    snippets: tuple[str, ...] = ()
    field: str = ""
    control: str = ""
    # 0.8.60: the row's group, section and sub-group (``settings_layout.subgroup_path``), which
    # the result line names.
    path: str = ""


@dataclass(frozen=True, slots=True)
class _SectionCard:
    link: QWidget | None
    essentials: QWidget | None
    toggle: QToolButton | None
    advanced: QWidget | None


@dataclass(slots=True)
class _ColumnFit:
    """What a group's names column was last laid out from (0.8.61, ``align_label_column``).

    A window resize gives a shown group a new width. When its names column keeps the same
    width there (the widest description and ``FIT_GAP`` still fit), its labels, rows and
    dividers need nothing beyond Qt's own resize: ``SettingsWorkspace._align_group`` stops at
    ``keeps_width``. 0.8.60 measured every row's text, re-laid every form out and settled the
    group twice at each step of a resize (about twice 0.8.59's time per step)."""

    narrow: bool
    share: float | None
    viewport: int
    # The viewport's width less the width of the forms' two columns (margins and the gap).
    chrome: int
    minimum: int
    natural: int
    control_minimum: int
    width: int
    labels: tuple[QWidget, ...]
    rows: tuple[int, ...]

    def width_at(self, viewport: int) -> int:
        usable = viewport - self.chrome
        share = fitted_share(usable, self.natural) if self.share is None else self.share
        return column_width(
            usable, share, minimum=self.minimum, control_minimum=self.control_minimum
        )


def _form_row_counts(group: _GroupPage) -> tuple[int, ...]:
    return tuple(
        form.rowCount()
        for form_widget in (*group.forms, *group.advanced_forms)
        if isinstance(form := form_widget.layout(), QFormLayout)
    )


def keeps_width(group: _GroupPage, viewport: int, share: float | None) -> bool:
    """Whether ``group``'s wide names column keeps its width when the group's viewport is
    ``viewport`` wide: the same rows, names and descriptions (their measures are kept by the
    labels until one changes) and the same width from them (0.8.61)."""

    fit = group.column
    if fit is None or fit.narrow or fit.share != share or viewport <= 0:
        return False
    if viewport == fit.viewport:
        return True  # the step's other request (the group's resize and the workspace's fit)
    if fit.width_at(viewport) != fit.width:
        return False
    if _form_row_counts(group) != fit.rows or not all(isValid(label) for label in fit.labels):
        return False
    if max(label.minimumSizeHint().width() for label in fit.labels) != fit.minimum:
        return False
    if share is None and max(natural_label_width(label) for label in fit.labels) != fit.natural:
        return False
    fit.viewport = viewport
    return True


@dataclass(slots=True)
class _GroupPage:
    group: SettingsGroup
    scroll: QScrollArea
    page: QWidget
    sections: dict[str, _SectionCard]
    pending_rows: list[tuple[SettingPlacement, SourceRow]]
    # A page is shown before its editors are ready. Exact-field navigation can finish it.
    build: Iterator[None] | None = None
    attached: bool = False
    # 0.8.58: each form's divider between its names and its controls (made with the form's
    # info buttons, when the group is first shown).
    dividers: dict[int, ColumnDivider] = dataclass_field(default_factory=dict)
    # 0.8.60: the group's title and its status line (no status line: nothing waits for a switch).
    header: GroupHeader | None = None
    strip: StatusStrip | None = None
    # 0.8.61: what the names column was last laid out from (None: lay it out in full next time),
    # and whether that layout was left for Qt's next turns (not settled since).
    column: _ColumnFit | None = None
    unsettled: bool = False

    @property
    def forms(self) -> tuple[QWidget, ...]:
        return tuple(card.essentials for card in self.sections.values() if card.essentials)

    @property
    def advanced_forms(self) -> tuple[QWidget, ...]:
        return tuple(card.advanced for card in self.sections.values() if card.advanced)


def _sides(widget: QWidget) -> int:
    """The width ``widget`` and its layout keep from their contents, left and right."""

    margins = widget.contentsMargins()
    total = margins.left() + margins.right()
    layout = widget.layout()
    if layout is not None:
        inner = layout.contentsMargins()
        total += inner.left() + inner.right()
    return total


def form_room(form_widget: QWidget, page: QWidget, viewport_width: int) -> int:
    """The width a section form of ``page`` has for its rows when the page is
    ``viewport_width`` wide: the page's, its card's and the form's own margins taken off."""

    room = viewport_width - _sides(form_widget)
    node = form_widget.parentWidget()
    while node is not None:
        room -= _sides(node)
        if node is page:
            break
        node = node.parentWidget()
    return room


def _form_rows(form: QFormLayout) -> Iterator[tuple[QWidget | None, QWidget | None]]:
    for row in range(form.rowCount()):
        yield (
            form_row_widget(form, row, QFormLayout.ItemRole.LabelRole),
            form_row_widget(form, row, QFormLayout.ItemRole.FieldRole),
        )


def _set_label_width(label: QWidget, width: int) -> None:
    label.setFixedWidth(width)
    if isinstance(label, QLabel) and label.wordWrap():
        # The form can still use a shorter row measured before the column narrowed.
        # Reserve the wrapped title and its captions at this width, including when
        # the column widens again and the row can shrink.
        label.setMinimumHeight(label.heightForWidth(width))
    # Its form measures it again: a caption polished while its row was hidden (a group not
    # shown yet, a folded Advanced) changed the label's height without telling the form, which
    # then cut the description's last line off.
    label.updateGeometry()


def natural_label_width(label: QWidget) -> int:
    """The width ``label`` takes with every line of its name and description unwrapped."""

    if isinstance(label, SettingsRowLabel):
        return label.natural_width()
    if isinstance(label, QLabel) and label.wordWrap():
        flags = Qt.TextFlag.TextShowMnemonic.value
        margins = label.contentsMargins()
        extra = margins.left() + margins.right() + 2 * label.margin() + max(0, label.indent())
        return label.fontMetrics().size(flags, label.text()).width() + extra + 2
    return label.sizeHint().width()


def align_label_column(
    group: _GroupPage,
    share: float | None = None,
    *,
    narrow: bool = False,
    viewport_width: int | None = None,
) -> int:
    """V-16 (0.8.36, part RD): one names column per group, every section's form putting its
    controls at the same place. 0.8.58: the names column takes ``share`` of the width the form
    has for its two columns (the divider sets it), within what the names and the controls need;
    every control is capped (``settings_columns.cap_control``). 0.8.59: without a share (the
    divider never dragged, or reset) the column is as wide as the group's widest name or
    description line (``settings_columns.fitted_share``), essentials and Advanced alike, so it
    does not move when Advanced unfolds. In the narrow layout (``narrow``, rows under their
    names) each name takes the row's whole width. Measured each time the group is shown or
    resized, so a new Text size or window width is followed. Returns the names column's width
    (0 in the narrow layout or before the group has a width)."""

    forms = [
        (form_widget, form)
        for form_widget in (*group.forms, *group.advanced_forms)
        if isinstance(form := form_widget.layout(), QFormLayout)
    ]
    labels = [label for _widget, form in forms for label, _field in _form_rows(form) if label]
    viewport = group.scroll.viewport().width() if viewport_width is None else viewport_width
    if not labels or not forms or viewport <= 0:
        return 0
    for label in labels:
        label.ensurePolished()  # measured in the style sheet's font, shown or not
    first_widget, first_form = forms[0]
    room = form_room(first_widget, group.page, viewport)
    wrapped = narrow or any(
        form.rowWrapPolicy() == QFormLayout.RowWrapPolicy.WrapAllRows for _widget, form in forms
    )
    for _widget, form in forms:
        for _label, field in _form_rows(form):
            if field is not None:
                cap_control(field)
    if wrapped:
        group.column = None  # every name takes the row's width: laid out at each new width
        for label in labels:
            _set_label_width(label, max(1, room))
        _remeasure(forms)
        return 0
    spacing = max(first_form.horizontalSpacing(), 0)
    minimum = max(label.minimumSizeHint().width() for label in labels)
    usable = room - spacing
    natural = max(natural_label_width(label) for label in labels) if share is None else 0
    fit = _ColumnFit(
        narrow=False,
        share=share,
        viewport=viewport,
        chrome=viewport - usable,
        minimum=minimum,
        natural=natural,
        control_minimum=control_minimum(first_widget),
        width=0,
        labels=tuple(labels),
        rows=tuple(form.rowCount() for _widget, form in forms),
    )
    width = fit.width = fit.width_at(viewport)
    for label in labels:
        _set_label_width(label, width)
    _remeasure(forms)
    group.column = fit
    return width


def _remeasure(forms: Sequence[tuple[QWidget, QFormLayout]]) -> None:
    """Have each form measure its rows again: a row hidden with its folded form (or its group
    not shown yet, or turned for the narrow layout then) does not tell the form when its height
    changes, and a form that kept the old height cut a description's last line off."""

    for _widget, form in forms:
        for row in range(form.rowCount()):
            for role in (QFormLayout.ItemRole.FieldRole, QFormLayout.ItemRole.SpanningRole):
                widget = form_row_widget(form, row, role)
                if widget is not None:
                    widget.updateGeometry()
        form.invalidate()


def form_minimum_width(form_widget: QWidget) -> int:
    """The narrowest ``form_widget`` gets beside its names at their narrowest (the names column's
    fixed width left out): what the wide layout needs."""

    form = form_widget.layout()
    if not isinstance(form, QFormLayout):
        return form_widget.minimumSizeHint().width()
    spacing = max(form.horizontalSpacing(), 0)
    names = fields = spans = 0
    for row in range(form.rowCount()):
        label = form_row_widget(form, row, QFormLayout.ItemRole.LabelRole)
        if label is not None and not label.isHidden():
            names = max(names, label.minimumSizeHint().width())
        fields = max(fields, form_row_minimum(form, row, QFormLayout.ItemRole.FieldRole))
        spans = max(spans, form_row_minimum(form, row, QFormLayout.ItemRole.SpanningRole))
    return max(names + spacing + fields, spans) + _sides(form_widget)


class _GroupRestyleWatch(QObject):
    """Aligns a group's label column again, on the next turn, when the group is restyled (a
    theme or Text size switch: the widest label changes with the font) or its scroll area
    changes size (a hidden group's width is stale until it is shown).

    0.8.37 (part UX): only a shown group is aligned; a hidden one is aligned when it is shown
    (its Show starts the timer again). Each alignment measures every row of the group (a call
    into Python for each wrapping check box): the window's first style sheet aligned all eight
    groups, about a thousand calls and the 403 ms pause right after the window showed.
    """

    def __init__(self, group: _GroupPage, align: Callable[[_GroupPage, bool], object]) -> None:
        super().__init__(group.page)
        self._group = group
        self._align_group = align
        # 0.8.61: only new widths since the last alignment (a resize step): the column is laid
        # out again only when its width changes (``keeps_width``).
        self._resized_only = True
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._align)
        group.page.installEventFilter(self)
        group.scroll.installEventFilter(self)

    def schedule(self) -> None:
        """Align the group again on the next turn (when it is shown then)."""

        self._resized_only = False
        self._timer.start()

    def _align(self) -> None:
        resized, self._resized_only = self._resized_only, True
        if self._group.scroll.isVisible():
            self._align_group(self._group, resized)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.Resize
            and isinstance(event, QResizeEvent)
            and event.size().width() == event.oldSize().width()
        ):
            # 0.8.60: only a new width moves the names column; a page that grew taller as its
            # rows took their heights would align it again, up to three times in one turn.
            return False
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.Show):
            self._resized_only = False
            self._timer.start()
        elif event.type() == QEvent.Type.Resize:
            self._timer.start()
        return False


class _ElidedLabel(QLabel):
    """One line that ends in an ellipsis when it does not fit (the save bar's change list)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_full_text(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._elide()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        metrics = QFontMetrics(self.font())
        super().setText(
            metrics.elidedText(self._full, Qt.TextElideMode.ElideRight, max(0, self.width()))
        )


class ProfileChooser(QComboBox):
    """The same setting and keyboard controls, with the related commands in its popup."""

    caption = ""

    def __init__(self) -> None:
        super().__init__()
        self.menu = QMenu(self)
        self.menu.setObjectName("settingsProfileMenu")
        self.setMinimumHeight(40)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def text(self) -> str:
        return self.caption or self.currentText()

    def initStyleOption(self, option: QStyleOptionComboBox, /) -> None:
        super().initStyleOption(option)
        option.currentIcon = category_icon("kind-sliders", _theme_tokens()["accent"])
        option.iconSize = QSize(16, 16)
        option.currentText = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, max(1, self.width() - 54)
        )

    def showPopup(self) -> None:
        self.menu.setMinimumWidth(268)
        self.menu.popup(self.mapToGlobal(QPoint(0, self.height() + 4)))

    def hidePopup(self) -> None:
        self.menu.hide()
        super().hidePopup()


class SettingsWorkspace(QWidget):
    """The Settings workspace: profile card, group index, one group at a time and the save
    bar, with stable object names and controller callbacks."""

    deferred_editors_ready = Signal(QWidget)
    unread_choice_edited = Signal()
    # 0.8.58: the names column's share after the user moved the divider (None: put back to half
    # and half), a moment after the last move; the window remembers it (interface state).
    description_share_changed = Signal(object)
    pinnable = frozenset(item.field for item in SETTINGS_REFERENCE)
    SHARE_SAVE_MS = 400

    def __init__(
        self,
        callbacks: SettingsCallbacks,
        tab_factories: SettingsTabFactories,
        parent: QWidget | None = None,
        *,
        defer_group_pages: bool = False,
        database: Path | None = None,
        inbox_window: Any = None,
    ) -> None:
        super().__init__(parent)
        self._inbox_window = inbox_window
        self.inbox_panel: Any = None
        self.setObjectName("settingsPage")
        self._callbacks = callbacks
        self._database = database
        self._overviews: list[OverviewPanel] = []
        self._defer_group_pages = defer_group_pages
        self._description_share: float | None = None
        self._share_save_timer = QTimer(self)
        self._share_save_timer.setSingleShot(True)
        self._share_save_timer.setInterval(self.SHARE_SAVE_MS)
        self._share_save_timer.timeout.connect(
            lambda: self.description_share_changed.emit(self._description_share)
        )
        self._source_group: dict[QWidget, int] = {}
        self._info_started = False
        self._width_timer = deferred_layout_timer(self, self._follow_width)
        # A menu that folds on resize posts a second layout with the space it freed.
        # Wait for that layout before switching between stacked and side-by-side rows.
        self._resize_timer = deferred_layout_timer(self, self._width_timer.start)
        self._show_timer = deferred_layout_timer(self, self._prepare_visible)
        self._group_build_timer = deferred_layout_timer(self, self._build_group_turn)
        self._profile_values: Mapping[str, str] = {}
        self._saved_values: Mapping[str, str] = {}
        self._comparison_invalid = False
        self.pinned_fields: tuple[str, ...] = ()
        self.setting_list: SettingsList | None = None
        self._named_profile: str | None = None
        self._details_dialog: SettingDetailsDialog | None = None
        self._inspector: SettingInspector | None = None
        self._inspector_layout_timer = QTimer(self)
        self._inspector_layout_timer.setSingleShot(True)
        self._inspector_layout_timer.timeout.connect(self._layout_inspector)
        self._form_editors: dict[str, tuple[QFormLayout, QWidget]] = {}
        self._validation_rows: dict[str, QLabel] = {}
        self._unread_rows: dict[str, QLabel] = {}
        self._unread_choices: dict[str, str] = {}
        self.confirmed_choices: set[str] = set()
        self._invalid_field: str | None = None
        self._credential_attention: frozenset[str] = frozenset()
        self._value_problem = ""
        self._marks: dict[str, ProfileMark] = {}
        self._pending: tuple[PendingChange, ...] = ()
        self._changed_from_profile: tuple[str, ...] = ()
        self._read_only = False
        # 0.8.60: what waits for another setting greys while that setting is off.
        self._gates = GateBinder(
            lambda name: self.find_control(name, build=False), _setting_name, self
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 0)
        layout.setSpacing(10)

        layout.addLayout(self._build_header(callbacks))
        # 0.8.20 (user feedback): how to open a setting's informational, said
        # once here instead of in every info button's tooltip.
        self.info_hint = QLabel(SETTINGS_INFO_HINT)
        self.info_hint.setObjectName("settingsInfoHint")
        self.info_hint.setProperty("typeStyle", "caption")
        self.info_hint.setWordWrap(True)
        self.info_hint.setAccessibleName("How to read a setting's details")
        layout.addWidget(self.info_hint)

        self.search_results = QListWidget()
        self.search_results.setObjectName("settingsSearchResults")
        self.search_results.setAccessibleName("Matching settings")
        self.search_results.setToolTip(
            "Choose a result to open its Settings group and focus the setting."
        )
        self.search_results.setItemDelegate(SettingsSearchResultDelegate(self.search_results))
        self.search_results.setMaximumHeight(224)
        self.search_results.hide()
        layout.addWidget(self.search_results)

        body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        body.setSpacing(16)
        self._body = body
        self._narrow = False
        self._wrapped_labels: list[QLabel] = []
        self._turned_rows: list[QBoxLayout] = []
        self._form_policies: dict[QFormLayout, QFormLayout.RowWrapPolicy] = {}
        self._wide_need: int | None = None
        body.addWidget(self._build_side_column())
        self.group_stack = QStackedWidget()
        self.group_stack.setObjectName("settingsGroupStack")
        self.group_stack.setAccessibleName("Settings category")
        self.group_stack.installEventFilter(self)
        self.group_index.installEventFilter(self)
        body.addWidget(self.group_stack, 1)
        layout.addLayout(body, 1)

        # The forms of the former tabs build the rows; their pages stay as empty, hidden
        # children (an object a builder parented to its page lives as long as the window).
        self._legacy_holder = QWidget(self)
        self._legacy_holder.setObjectName("settingsFormBuilders")
        self._legacy_holder.hide()
        self._deferred_group_by_control: dict[str, int] = {}
        self._pending_search: _SettingsSearchEntry | None = None
        legacy_pages: list[tuple[str, QWidget]] = []
        for key in SETTINGS_TAB_KEYS:
            factory: Callable[[], QWidget] = getattr(tab_factories, key)
            page = factory()
            page.setParent(self._legacy_holder)
            legacy_pages.append((key, page))
        self._groups: list[_GroupPage] = []
        self._group_watches: list[_GroupRestyleWatch] = []
        # Each setting's row label: its plain title until the row's info button or profile mark
        # needs a ``SettingsRowLabel`` (``_row_label``).
        self._row_labels: dict[str, QLabel] = {}
        self._title_fields: dict[QLabel, list[str]] = {}
        self._row_fields: dict[str, tuple[str, ...]] = {}
        search_rows = self._build_groups(legacy_pages)

        # 0.7.71 (part B): the round info button of every setting and its details window.
        # 0.8.x (faster start-up): every control is described now (its tooltip, What's This
        # and search text); a group's info buttons are added when the group is first shown
        # (install_info_buttons).
        self._info_buttons: dict[int, tuple[SettingInfoButton, ...]] = {}
        # 0.8.35 (part QA): the desktop application adds a group's Advanced info buttons a form
        # per event-loop turn after its essentials (``progressive_info``); the forms whose
        # buttons are there, by group, and the groups with forms still to do.
        self.progressive_info = False
        self._info_done: dict[int, set[int]] = {}
        self._info_waiting: list[int] = []
        self._info_steps: dict[int, Iterator[None]] = {}
        self._info_timer = QTimer(self)
        self._info_timer.setSingleShot(True)
        self._info_timer.setInterval(0)
        self._info_timer.timeout.connect(self._install_waiting_info)
        self._prepare_info_buttons()
        self.group_stack.currentChanged.connect(self._group_shown)
        self._search_entries = self._build_search_entries(search_rows)
        self.search_box.setPlaceholderText(f"Search all {len(SETTINGS_REFERENCE):,} settings…")
        self._search_timer = QTimer(self, singleShot=True, interval=75)
        self._search_timer.timeout.connect(self._finish_typing)
        self.search_box.installEventFilter(self)
        self.search_results.currentRowChanged.connect(
            lambda _row: self.search_results.doItemsLayout()
        )
        self.search_box.textChanged.connect(self._search_changed)
        self.search_box.returnPressed.connect(self._open_current_search_result)
        self.search_results.itemClicked.connect(self._open_search_result)
        self.search_results.itemActivated.connect(self._open_search_result)

        layout.addWidget(self._build_save_bar(callbacks))
        self._save_bar_sample: QFrame | None = None
        layout.addWidget(self.save_status)
        for sequence in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self._save_from_shortcut)
        self.group_index.setCurrentRow(0)
        self.show_pending(())
        self.show_profile_state(self.profile_combo.currentData() or "recommended", (), {})

    # -- construction -----------------------------------------------------------------------

    def _build_header(self, callbacks: SettingsCallbacks) -> QVBoxLayout:
        title_row = QHBoxLayout()
        title_row.setSpacing(12)
        self._title_row = title_row
        title = QLabel("Settings")
        title.setObjectName("settingsTitle")
        title.setAccessibleName("Settings workspace")
        title_row.addWidget(title)
        self.search_box = QLineEdit()
        self.search_box.setObjectName("settingsSearchEdit")
        self.search_box.setAccessibleName("Search settings")
        enable_search_clear(self.search_box)
        self.search_box.setMinimumWidth(280)
        self.search_box.setMaximumWidth(460)
        self.search_box.setToolTip(
            "Search group names, setting names, choices, help text and each setting's details. "
            "Results update while you type."
        )
        add_line_edit_icon(self.search_box, "search")
        name = f"{self.search_box.accessibleName()}: {words.LIBRARY_CLEAR()}"
        self._clear_search = reach_clear_button(self.search_box, name)
        title_row.addWidget(self.search_box, 1)
        self.search_status = QLabel("")
        self.search_status.setWordWrap(True)
        self.search_status.setObjectName("settingsSearchStatus")
        self.search_status.setAccessibleName("Settings search result count")
        title_row.addWidget(self.search_status)
        title_row.addStretch(1)
        # The switch is a one-row form so its label carries the setting's info button.
        switch = QWidget()
        switch.setObjectName("settingsShowAdvancedRow")
        switch_form = QFormLayout(switch)
        switch_form.setContentsMargins(0, 0, 0, 0)
        self.show_advanced_box = QCheckBox()
        self.show_advanced_box.setObjectName("settingsShowAdvancedCheckBox")
        self.show_advanced_box.setAccessibleName("Always show advanced settings")
        self.show_advanced_box.setToolTip(
            "Show every group's advanced settings unfolded; saved the moment you switch it."
        )
        self.show_advanced_box.toggled.connect(self._show_advanced_toggled)
        switch_label = QLabel("Always show advanced")
        switch_label.setBuddy(self.show_advanced_box)
        switch_form.addRow(switch_label, self.show_advanced_box)
        self._switch_row = switch
        title_row.addWidget(switch)
        self._documentation_link = DocumentationLinkButton("settings", callbacks.show_documentation)
        title_row.addWidget(self._documentation_link)
        # 0.8.x (unreleased): the narrow layout puts the search on a row of its own under the
        # title (empty, it takes no room).
        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        header.addLayout(title_row)
        self._search_row = QHBoxLayout()
        self._search_row.setSpacing(12)
        header.addLayout(self._search_row)
        return header

    def _build_side_column(self) -> QWidget:
        column = QWidget()
        column.setObjectName("settingsSideColumn")
        column_layout = QVBoxLayout(column)
        column_layout.setContentsMargins(0, 0, 0, 0)
        column_layout.setSpacing(10)

        card = QFrame()
        card.setObjectName("settingsProfileCard")
        card.setAccessibleName("Starting profile")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(6)
        profile_row = QWidget()
        profile_row.setObjectName("settingsProfileRow")
        profile_form = QFormLayout(profile_row)
        profile_form.setContentsMargins(0, 0, 0, 0)
        profile_form.setHorizontalSpacing(0)
        profile_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        profile_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.profile_combo = ProfileChooser()
        self.profile_button = self.profile_combo
        self.profile_menu = self.profile_combo.menu
        self.profile_menu.aboutToShow.connect(self._profile_actions)
        self.profile_combo.setObjectName("settingsStartingProfileComboBox")
        self.profile_combo.setAccessibleName("Starting profile")
        for preset in SETTINGS_PRESETS:
            self.profile_combo.addItem(preset.label, preset.key)
            self.profile_combo.setItemData(
                self.profile_combo.count() - 1, preset.summary, Qt.ItemDataRole.ToolTipRole
            )
        self.profile_combo.setToolTip(
            "Change profile: its values become unsaved changes that the save bar lists before Save."
        )
        set_search_terms(self.profile_combo, "profile", "preset", "change profile", "defaults")
        self.profile_combo.activated.connect(self._profile_activated)
        profile_label = QLabel("Starting profile")
        profile_label.setObjectName("settingsProfileCaption")
        profile_label.setBuddy(self.profile_combo)
        profile_label.hide()
        profile_form.addRow(profile_label, self.profile_combo)
        self._profile_row = profile_row
        card_layout.addWidget(profile_row)
        commands = QWidget(card)
        commands.hide()
        self.profile_change_count = QPushButton(commands)
        self.profile_change_count.setObjectName("settingsProfileChangeCount")
        self.profile_change_count.setProperty("kind", "quiet")
        self.profile_change_count.setMinimumHeight(24)
        self.profile_change_count.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
        )
        self.profile_change_count.clicked.connect(lambda: self._show_list(compare=True))
        self.profile_reset_button = QPushButton("Reset all to the profile", commands)
        self.profile_reset_button.setObjectName("settingsProfileResetButton")
        self.profile_reset_button.setProperty("actionIcon", "undo")
        self.profile_reset_button.setProperty("kind", "quiet")
        self.profile_reset_button.setToolTip(
            "Set every setting changed from the profile back to the profile's value. The save "
            "bar lists them; Save keeps them, Discard undoes them."
        )
        self.profile_reset_button.clicked.connect(self._reset_all_to_profile)
        self.saved_profiles_button = QPushButton("Saved profiles…", commands)
        self.saved_profiles_button.setObjectName("settingsSavedProfilesButton")
        self.saved_profiles_button.setProperty("kind", "quiet")
        self.saved_profiles_button.setProperty("actionIcon", "none")
        if self._callbacks.open_named_profiles is not None:
            self.saved_profiles_button.clicked.connect(self._callbacks.open_named_profiles)
        else:
            self.saved_profiles_button.hide()
        self.pins_button = QPushButton(places.PINS(), commands)
        self.pins_button.setObjectName("settingsPinsButton")
        self.pins_button.setProperty("kind", "quiet")
        self.pins_button.setMinimumHeight(24)
        self.pins_button.setAccessibleName(places.PINS())
        self.pins_button.clicked.connect(lambda: self._show_list(compare=False))
        # Said before the first change: the save bar with the same command comes only then.
        self.try_rules_link = QPushButton(words.TRY_TITLE())
        self.try_rules_link.setObjectName("settingsTryRulesLink")
        self.try_rules_link.setProperty("kind", "quiet")
        self.try_rules_link.setProperty("actionIcon", "none")
        self.try_rules_link.setMinimumHeight(24)
        self.try_rules_link.setAccessibleName(words.TRY_TITLE())
        self.try_rules_link.setToolTip(words.TRY_HELP())
        if self._callbacks.try_rules is not None:
            self.try_rules_link.clicked.connect(self._callbacks.try_rules)
        else:
            self.try_rules_link.hide()
        self._title_row.addWidget(self.try_rules_link)
        self.profile_card = card
        column_layout.addWidget(card)

        self.group_index = QListWidget()
        self.group_index.setObjectName("settingsGroupIndex")
        self.group_index.setAccessibleName("Settings categories")
        self.group_index.setToolTip("Choose a category. Up and Down move between categories.")
        self.group_index.setIconSize(QSize(16, 16))
        self.group_index.setItemDelegate(CategoryRailDelegate(self.group_index))
        for group in SETTINGS_GROUPS:
            item = QListWidgetItem(group_caption(group))
            item.setData(Qt.ItemDataRole.UserRole, group.key)
            item.setData(_COUNT_ROLE, len(group_settings(group.key)))
            item.setData(Qt.ItemDataRole.AccessibleTextRole, group_caption(group))
            self.group_index.addItem(item)
        self.group_index.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.group_index.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.group_index.currentRowChanged.connect(self._group_chosen)
        column_layout.addWidget(self.group_index, 1)
        # 0.8.x (unreleased, part U): the narrow layout's one-line Group choice (the list's
        # groups, in step with it both ways; Up and Down move between them).
        self.group_choice_row = QWidget()
        self.group_choice_row.setObjectName("settingsGroupChoiceRow")
        _mark_transparent(self.group_choice_row)
        choice_form = QFormLayout(self.group_choice_row)
        choice_form.setContentsMargins(0, 0, 0, 0)
        self.group_choice = QComboBox()
        self.group_choice.setObjectName("settingsGroupChoice")
        self.group_choice.setAccessibleName("Settings group")
        self.group_choice.setToolTip("Choose a group of settings. Up and Down move between them.")
        for group in SETTINGS_GROUPS:
            self.group_choice.addItem(group_caption(group), group.key)
            self.group_choice.setItemData(
                self.group_choice.count() - 1, group.description, Qt.ItemDataRole.ToolTipRole
            )
        self.group_choice.currentIndexChanged.connect(self._group_choice_changed)
        choice_label = QLabel("Group")
        choice_label.setObjectName("settingsGroupChoiceCaption")
        choice_label.setBuddy(self.group_choice)
        choice_form.addRow(choice_label, self.group_choice)
        self.group_choice_row.hide()
        column_layout.addWidget(self.group_choice_row)
        self._side_column = column
        self._column_layout = column_layout
        self._side_column_fit = QTimer(self, singleShot=True, interval=0)
        self._side_column_fit.timeout.connect(self._fit_side_column)
        self._fit_side_column()
        self._refresh_category_icons()
        return column

    def _fit_side_column(self) -> None:
        if getattr(self, "_narrow", False):
            return  # the narrow layout's column is as wide as the workspace
        metrics = QFontMetrics(self.group_index.font())
        widest = max(metrics.horizontalAdvance(group_caption(group)) for group in SETTINGS_GROUPS)
        self._side_column.setFixedWidth(max(245, widest + 88))

    def _profile_actions(self) -> None:
        menu = self.profile_menu
        menu.clear()
        info = menu.addAction(self.profile_combo.accessibleName())
        info.triggered.connect(lambda: self._profile_help())
        for index in range(self.profile_combo.count()):
            action = menu.addAction(self.profile_combo.itemText(index))
            action.setCheckable(True)
            action.setChecked(
                self._named_profile is None and index == self.profile_combo.currentIndex()
            )
            action.setEnabled(not self._read_only)
            action.triggered.connect(lambda _checked=False, i=index: self._profile_activated(i))
        menu.addSeparator()

        def command(label: str, button: QPushButton) -> None:
            item = menu.addAction(button.icon(), label)
            item.setEnabled(button.isEnabled())
            item.setToolTip(button.toolTip())
            item.triggered.connect(button.click)

        command(
            f"{places.PROFILE_DIFFERENCES()}    {len(self._changed_from_profile):,}",
            self.profile_change_count,
        )
        command(self.profile_reset_button.text(), self.profile_reset_button)
        command(self.pins_button.text(), self.pins_button)
        menu.addSeparator()
        if self._callbacks.open_named_profiles is not None:
            command(self.saved_profiles_button.text(), self.saved_profiles_button)
        for name, caption in (
            ("exportSettingsProfileButton", places.PROFILE_EXPORT()),
            ("importSettingsProfileButton", places.PROFILE_IMPORT()),
        ):
            target = self.findChild(QPushButton, name)
            if target is not None:
                command(caption, target)

    def _profile_help(self) -> None:
        self._install_header_info()
        for button in self._info_buttons[self._HEADER_INFO]:
            if any(ref.field == "settings_starting_profile" for ref in button.references):
                button.click()
                break

    def _refresh_category_icons(self) -> None:
        tokens = _theme_tokens()
        self.saved_profiles_button.setIcon(category_icon("settings-profiles", tokens["text2"]))
        self.profile_change_count.setIcon(category_icon("kind-list", tokens["text2"]))
        for index, group in enumerate(SETTINGS_GROUPS):
            colour = tokens["accent" if index == self.group_index.currentRow() else "text2"]
            self.group_index.item(index).setIcon(category_icon(group.icon, colour))

    def _show_category_state(
        self, changes: Sequence[PendingChange], invalid_field: str | None
    ) -> None:
        pending = Counter(
            placement(change.field).group
            for change in changes
            if change.field not in WORKSPACE_FIELDS and change.field != NAMED_PROFILE_CHANGE
        )
        invalid_group = placement(invalid_field).group if invalid_field else None
        for index, group in enumerate(SETTINGS_GROUPS):
            item = self.group_index.item(index)
            count = item.data(_COUNT_ROLE)
            unsaved = pending[group.key]
            needs_attention = group.key == invalid_group or group.key in self._credential_attention
            item.setData(_PENDING_ROLE, unsaved)
            item.setData(_ATTENTION_ROLE, needs_attention)
            status = [f"{count:,} settings"]
            if unsaved:
                status.append(f"{unsaved:,} unsaved")
            if needs_attention:
                status.append("needs attention")
            description = f"{group.description} " + ", ".join(status)
            item.setToolTip(description)
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, description)

    def set_credential_attention(self, group: str, needed: bool) -> None:
        if needed != (group in self._credential_attention):
            if needed:
                self._credential_attention |= {group}
            else:
                self._credential_attention -= {group}
            self._show_category_state(self._pending, self._invalid_field)

    # -- the narrow layout (0.8.x unreleased, part U) ---------------------------------------------

    @property
    def narrow(self) -> bool:
        """Whether the workspace shows its narrow layout (see ``NARROW_WIDTH``)."""

        return self._narrow

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            self._width_timer.stop()
            self._resize_timer.start()

    def _follow_width(self) -> None:
        # Hidden pages can still have the default width instead of their laid-out width.
        if self.isVisible():
            turned = self._set_narrow(self.width() < self.narrow_width())
            # 0.8.60 (Settings groups): the shown group's names column and its panels' row
            # heights follow the width now, outside the resize or show event that queued this.
            # 0.8.61: nothing is laid out again when the column keeps its width (the group's own
            # resize asked for the same a moment before).
            current = self.group_stack.currentIndex()
            if 0 <= current < len(self._groups) and self._groups[current].scroll.isVisible():
                self._align_group(self._groups[current], settle=True, resized=not turned)
            self._inspector_layout_timer.start(0)

    def narrow_width(self) -> int:
        """Below this width the workspace takes its narrow layout: ``NARROW_WIDTH``, or more
        when the wide layout's groups need more room beside the left column (larger text)."""

        points = font_points(self.font())
        for least, width in NARROW_WIDTH_LARGER_TEXT:
            if points >= least:
                return width
        if self._wide_need is None and not self._narrow and self._groups:
            self._wide_need = self._measure_wide_need()
        return max(NARROW_WIDTH, min(NARROW_WIDTH_MAX, self._wide_need or 0))

    def _measure_wide_need(self) -> int:
        """The width the wide layout needs for its widest group (its Advanced open)."""

        widest = 0
        for group in self._groups:
            if not group.attached:
                continue
            # 0.8.58: each form at its names' narrowest (the names column's width is fixed to
            # the room it has, so the page's own minimum follows the window, not the need).
            for form_widget in (*group.forms, *group.advanced_forms):
                chrome = -form_room(form_widget, group.page, 0) - _sides(form_widget)
                widest = max(widest, form_minimum_width(form_widget) + chrome)
        layout = self.layout()
        outer = 0
        if layout is not None:
            contents = layout.contentsMargins()
            outer = contents.left() + contents.right()
        scroll_bar = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        return widest + self._side_column.width() + self._body.spacing() + outer + scroll_bar

    def _set_narrow(self, narrow: bool) -> bool:
        """The profile card as one row and the Group choice box above the group (``narrow``),
        or the left column of the wide layout. Returns whether the layout turned."""

        if narrow == self._narrow:
            return False
        self._narrow = narrow
        self._narrow_rows(narrow)
        current = self.group_stack.currentIndex()
        if 0 <= current < len(self._groups) and self._groups[current].attached:
            self._align_group(self._groups[current])
        if narrow:
            self._body.setDirection(QBoxLayout.Direction.TopToBottom)
            self._side_column.setMinimumWidth(0)
            self._side_column.setMaximumWidth(_WIDGET_SIZE_MAX)
            self._column_layout.setStretchFactor(self.group_index, 0)
            # The search on its own row under the title.
            for widget in (self.search_box, self.search_status):
                self._title_row.removeWidget(widget)
            self._search_row.addWidget(self.search_box, 1)
            self._search_row.addWidget(self.search_status)
            self.group_index.hide()
            self.group_choice_row.show()
        else:
            self._body.setDirection(QBoxLayout.Direction.LeftToRight)
            self._column_layout.setStretchFactor(self.group_index, 1)
            for widget in (self.search_box, self.search_status):
                self._search_row.removeWidget(widget)
            self._title_row.insertWidget(1, self.search_box, 1)
            self._title_row.insertWidget(2, self.search_status)
            self.group_choice_row.hide()
            self.group_index.show()
            self._fit_side_column()
        return True

    def _narrow_rows(self, narrow: bool) -> None:
        """In the narrow layout each setting's name goes above its control, every line of text
        in a group wraps, a row of controls wider than ``NARROW_ROW_WIDTH`` puts them one under
        the other and the group's margins are smaller; the wide layout puts every one back as it
        was."""

        if not narrow:
            for label in self._wrapped_labels:
                label.setWordWrap(False)
            for layout in self._turned_rows:
                layout.setDirection(QBoxLayout.Direction.LeftToRight)
            self._wrapped_labels = []
            self._turned_rows = []
        for group in self._groups:
            self._reflow_group(group, narrow)

    def _reflow_group(self, group: _GroupPage, narrow: bool) -> None:
        page_layout = group.page.layout()
        if page_layout is not None:
            page_layout.setContentsMargins(*(_NARROW_PAGE_MARGINS if narrow else _PAGE_MARGINS))
        if group.strip is not None:
            group.strip.set_columns(2 if narrow else STATUS_TILES)
        for form_widget in (*group.forms, *group.advanced_forms):
            form = form_widget.layout()
            if isinstance(form, QFormLayout):
                if narrow:
                    self._form_policies.setdefault(form, form.rowWrapPolicy())
                    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
                elif form in self._form_policies:
                    form.setRowWrapPolicy(self._form_policies[form])
        if not narrow:
            return
        own = self.inbox_panel  # its words and rows wrap by themselves
        for text in group.page.findChildren(QLabel):
            if own is not None and own.isAncestorOf(text):
                continue
            if text.text() and not text.wordWrap() and text.pixmap().isNull():
                text.setWordWrap(True)
                self._wrapped_labels.append(text)
        for layout in _box_layouts(group.page):
            host = layout.parentWidget()
            if own is not None and host is not None and own.isAncestorOf(host):
                continue
            if (
                layout.direction() == QBoxLayout.Direction.LeftToRight
                and layout.minimumSize().width() > NARROW_ROW_WIDTH
                and not (layout.property("maintenanceRow") and self.width() > 560)
            ):
                layout.setDirection(QBoxLayout.Direction.TopToBottom)
                self._turned_rows.append(layout)

    def group_chooser(self) -> QWidget:
        """What chooses a group now: the list, or the Group choice box when narrow."""

        return self.group_choice if self._narrow else self.group_index

    def _group_choice_changed(self, index: int) -> None:
        if 0 <= index < len(self._groups) and self.group_index.currentRow() != index:
            self.group_index.setCurrentRow(index)

    def _build_groups(
        self, legacy_pages: Sequence[tuple[str, QWidget]]
    ) -> list[tuple[SourceRow, int, bool, str]]:
        leaders = arrange(collect_rows(legacy_pages, SETTINGS_REFERENCE))
        search_rows: list[tuple[SourceRow, int, bool, str]] = []
        for index, group in enumerate(SETTINGS_GROUPS):
            items = ordered(leaders, group.key)
            page = QWidget()
            page.setObjectName(group_page_name(group.key))
            page.setProperty("settingsGroupPage", True)
            page.setAccessibleName(f"{group_caption(group)} settings")
            scroll = QScrollArea()
            scroll.setObjectName(f"{group_page_name(group.key)}Scroll")
            scroll.setAccessibleName(f"{group_caption(group)} scroll area")
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setProperty("settingsGroupScroll", True)
            # Not a Tab stop: Tab moves straight from one setting to the next (each row's info
            # button, then its control), and QScrollArea scrolls the focused control into view.
            scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            page.setParent(scroll.viewport())
            page.hide()
            group_page = _GroupPage(group, scroll, page, {}, items)
            self.group_stack.addWidget(scroll)
            self._groups.append(group_page)
            for spec in OVERVIEWS:
                if spec.group == group.key:
                    panel = OverviewPanel(
                        spec,
                        page,
                        self._open_overview_row,
                        self._database,
                        self._callbacks.explain_songs,
                    )
                    panel.hide()
                    self._overviews.append(panel)
                    self._source_group[panel] = index
            self._group_watches.append(_GroupRestyleWatch(group_page, self._align_settled))
            for place, row in items:
                for source_row in (row, *row.companions):
                    self._source_group[source_row.field] = index
                    if source_row.label is not None:
                        self._source_group[source_row.label] = index
                    if isinstance(source_row.field, DeferredSettingsRows):
                        self._deferred_group_by_control.update(
                            (reference.control, index) for reference in source_row.references
                        )
                        self._deferred_group_by_control.update(
                            (display.control, index) for display in source_row.field.displays
                        )
                    search_rows.append(
                        (source_row, index, not place.essential, group_caption(group))
                    )
            if not self._defer_group_pages:
                self.attach_group(index)
        return search_rows

    def _begin_group_page(self, group_page: _GroupPage, *, progressive: bool) -> Iterator[None]:
        group = group_page.group
        page_layout = QVBoxLayout(group_page.page)
        page_layout.setContentsMargins(*(_NARROW_PAGE_MARGINS if self._narrow else _PAGE_MARGINS))
        page_layout.setSpacing(6)
        # 0.8.60: the group's title (Barlow, larger), icon and one-line summary.
        essentials = len(group_settings(group.key, ESSENTIAL))
        advanced_count = len(group_settings(group.key, ADVANCED))
        header = GroupHeader(
            group.icon,
            group_caption(group),
            group.description,
            f"{essentials + advanced_count:,} settings · {essentials:,} shown first · "
            f"{advanced_count:,} under Advanced",
        )
        group_page.header = header
        page_layout.addWidget(header)
        for panel in self._overviews:
            if panel.spec.group == group.key and not panel.spec.section:
                page_layout.addWidget(panel)
                panel.show()
        loading = QLabel("Loading settings…", group_page.page) if progressive else None
        if loading is not None:
            loading.setWordWrap(True)
            page_layout.addWidget(loading)
        page_layout.addStretch(1)
        # Attach an empty page so the scroll area never polishes a complete group at once.
        group_page.scroll.setWidget(group_page.page)
        build = self._build_group_page(group_page, page_layout, loading)
        group_page.build = build
        return build

    def _build_group_page(
        self, group_page: _GroupPage, page_layout: QVBoxLayout, loading: QLabel | None
    ) -> Iterator[None]:
        group = group_page.group
        first = group.sections[0].key
        # Any essential row, including a display-only row, has an explicit table entry.
        # Once the first form has them all, later sources can only fill its Advanced
        # form or another section. A missing platform-specific row waits for all sources.
        first_keys = {
            place.key
            for place in PLACEMENTS.values()
            if place.group == group.key and place.section == first and place.essential
        }
        gate_keys = {
            rule.parent
            for (group_key, section_key, _), rule in SUBGROUP_GATES.items()
            if group_key == group.key
            and section_key == first
            and placement(rule.parent).group == group.key
        }
        needed = first_keys | gate_keys
        sources: list[QWidget] = []
        ready: dict[int, list[SourceRow]] = {}
        builders = self._materialize_editors(group_page, ready, sources, needed)
        known = {
            key
            for _, row in group_page.pending_rows
            if not isinstance(row.field, DeferredSettingsRows)
            for key in (row.key, *row.fields)
        }
        while not needed.issubset(known):
            built = next(builders, None)
            if built is None:
                break
            known.update(key for row in built for key in (row.key, *row.fields))
            yield

        # Finish the status strip and row layout before a control can take a click.
        # Otherwise the first rows jump down when the strip appears above them.
        cards: list[QFrame] = []
        items = self._ready_group_rows(group_page, ready)
        for section in group.sections:
            regular = [
                row for place, row in items if place.section == section.key and place.essential
            ]
            if not regular and section.key == first:
                for _ in builders:
                    yield
                items = self._ready_group_rows(group_page, ready)
                regular = [
                    row for place, row in items if place.section == first and place.essential
                ]
            more = [
                row for place, row in items if place.section == section.key and not place.essential
            ]
            if not regular and not more:
                continue
            card = QFrame(group_page.page)
            card.hide()
            card.setObjectName(_camel(group.key, section.key, "card"))
            card.setProperty("settingsSectionCard", True)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 12, 12, 12)
            card_layout.setSpacing(6)
            section_heading = QLabel(section_caption(group.key, section))
            section_heading.setObjectName("settingsSectionHeading")
            section_heading.setProperty("typeStyle", "heading")
            section_heading.setWordWrap(True)
            card_layout.addWidget(section_heading)
            database_link: QPushButton | None = None
            if group.key == "safety" and section.key == "backups":
                for leader in regular:
                    for child in tuple(leader.companions):
                        if child.field.objectName() == "recoverySpace":
                            leader.companions.remove(child)
                            _, space = take_row(child)
                            card_layout.addWidget(space)
                            database_link = space.findChild(QPushButton, "recoveryDatabaseLink")
            link = add_section_guidance(card_layout, group.key, section.key, self.open_shortcut)
            for panel in self._overviews:
                if (panel.spec.group, panel.spec.section) == (group.key, section.key):
                    card_layout.addWidget(panel)
                    panel.show()
            essentials_form: QWidget | None = None
            if regular:
                essentials_form = yield from self._add_section_form(
                    card, group, section.key, regular, advanced=False
                )
                essentials_form.show()
                card_layout.addWidget(essentials_form)
                if database_link is not None:
                    card_layout.addWidget(database_link, 0, Qt.AlignmentFlag.AlignLeft)
                    self._source_group[database_link] = GROUP_KEYS.index(group.key)
            group_page.sections[section.key] = _SectionCard(link, essentials_form, None, None)
            page_layout.insertWidget(page_layout.count() - 1, card)
            cards.append(card)
            if essentials_form is not None:
                yield
            if section.key == first and regular:
                for _ in builders:
                    yield
                items = self._ready_group_rows(group_page, ready)
                more = [
                    row for place, row in items if place.section == first and not place.essential
                ]
            if more:
                advanced = yield from self._add_section_form(
                    card, group, section.key, more, advanced=True
                )
                toggle = self._section_toggle(group, section.key, more, advanced)
                card_layout.addWidget(toggle, 0, Qt.AlignmentFlag.AlignLeft)
                card_layout.addWidget(advanced)
                group_page.sections[section.key] = _SectionCard(
                    link, essentials_form, toggle, advanced
                )
                advanced.setVisible(toggle.isChecked())
                yield
        # The tiles precede the rows in the tab chain, even while building offscreen.
        strip = self._status_strip(group_page)
        group_page.strip = strip
        if strip is not None:
            strip.setParent(group_page.page)
        if loading is not None and self.progressive_info and self._info_started:
            # Captions change row heights. Build visible rows in bounded turns while
            # the cards are still hidden so a click never targets a moving editor.
            index = GROUP_KEYS.index(group.key)
            deadline = time.perf_counter() + self.INFO_TURN_SECONDS
            for widget in (*group_page.forms, *group_page.advanced_forms):
                if widget.isHidden():
                    continue
                while id(widget) not in self._info_done.get(index, ()):
                    self._install_one_form(index, widget, deadline=deadline)
                    if time.perf_counter() >= deadline:
                        yield
                        deadline = time.perf_counter() + self.INFO_TURN_SECONDS
        if loading is not None:
            loading.hide()
            loading.deleteLater()
        group_page.pending_rows.clear()
        for source in sources:
            source.deleteLater()
        if strip is not None:
            page_layout.insertWidget(1, strip)
            # Qt defers showing a newly inserted child of a visible layout. Reserve
            # the strip's height before the first frame with clickable controls.
            strip.show()
        if group.key == "inbox" and self._inbox_window is not None:
            from beatneat.application.inbox_rules import InboxRules
            from beatneat.ui.inbox_settings import INBOX_ROWS, InboxSettings, context

            window = self._inbox_window
            editors = {
                row.field: control
                for row in INBOX_ROWS
                if (control := group_page.page.findChild(QWidget, row.object_name)) is not None
            }
            self.inbox_panel = InboxSettings(
                InboxRules(window._session_factory),
                context(window),
                window=window,
                controls=editors,
            )
            page_layout.insertWidget(1, self.inbox_panel)
            self._source_group[self.inbox_panel] = GROUP_KEYS.index(group.key)
            if group_page.header is not None:  # it counts settings, the panel shows folders
                group_page.header.meta.hide()
        else:
            for card in cards:
                card.show()
        self._reflow_group(group_page, self._narrow)
        if self._changed_from_profile:
            self.show_profile_state(
                str(self.profile_combo.currentData()),
                self._changed_from_profile,
                self._profile_values,
                name=self._named_profile,
            )

    @staticmethod
    def _ready_group_rows(
        group_page: _GroupPage, ready: Mapping[int, list[SourceRow]]
    ) -> list[tuple[SettingPlacement, SourceRow]]:
        leaders = (
            actual
            for _, row in group_page.pending_rows
            for actual in (
                ready.get(id(row), ()) if isinstance(row.field, DeferredSettingsRows) else (row,)
            )
        )
        return ordered(leaders, group_page.group.key)

    def _materialize_editors(
        self,
        group_page: _GroupPage,
        ready: dict[int, list[SourceRow]],
        sources: list[QWidget],
        first_keys: set[str],
    ) -> Iterator[list[SourceRow]]:
        index = GROUP_KEYS.index(group_page.group.key)
        pending = [
            row for _, row in group_page.pending_rows if isinstance(row.field, DeferredSettingsRows)
        ]
        pending.sort(key=lambda row: not first_keys.intersection(row.fields))
        for row in pending:
            marker = cast(DeferredSettingsRows, row.field)
            source, form = _section_form("deferredSettingsRows")
            source.setParent(self._legacy_holder)
            sources.append(source)
            marker.build_rows(form)
            decorate_action_buttons(source)
            built = arrange(collect_rows(((row.tab, source),), row.references))
            if not built:
                raise RuntimeError("A deferred Settings group has no rows.")
            built[0].companions.extend(row.companions)
            for actual in built:
                for child in (actual, *actual.companions):
                    self._source_group[child.field] = index
                    if child.label is not None:
                        self._source_group[child.label] = index
            ready[id(row)] = built
            self.deferred_editors_ready.emit(source)
            take_row(row)
            self._source_group.pop(marker, None)
            marker.deleteLater()
            yield built

    def _add_section_form(
        self,
        card: QWidget,
        group: SettingsGroup,
        section: str,
        rows: list[SourceRow],
        *,
        advanced: bool,
    ) -> Generator[None, None, QWidget]:
        """One section's essentials (or Advanced) form. 0.8.60: a heading row starts each
        sub-group (its panel is painted behind its rows) and a setting that waits for another
        hangs from it, indented, with "Used when ..." above while it waits."""

        widget = PanelForm(section_form_name(group.key, section, advanced=advanced), card)
        widget.hide()
        form = widget.form
        if self._narrow:
            self._form_policies[form] = form.rowWrapPolicy()
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        heading: SubgroupHeading | None = None
        chain: list[str] = []
        runs: list[tuple[SubgroupHeading, list[tuple[SourceRow, QWidget]]]] = []
        gated: list[tuple[str, QWidget, GateHint | None]] = []
        added = 0
        for row in rows:
            subgroup = subgroup_of(row.key) or _loose_subgroup(group.key, section)
            if heading is None or subgroup.key != heading.subgroup.key:
                heading = SubgroupHeading(subgroup, first=heading is None)
                if row.key == "@recoveryMaintenanceGroup":
                    status = row.field.findChild(QLabel, "safeModeStatus")
                    if status is not None:
                        heading.line.setText(status.text())
                        heading.setAccessibleName(heading.title.text() + " · " + status.text())
                        status.hide()
                form.addRow(heading)
                runs.append((heading, []))
                chain = []
            gate = GATED_BY.get(row.key)
            depth = 0
            hint: GateHint | None = None
            if gate is not None and gate.parent in chain:
                depth = chain.index(gate.parent) + 1
                if chain[-1] == gate.parent:
                    # The parent's first dependent: "Used when ..." above it while it waits.
                    hint = GateHint(self._gates.sentence(gate), depth)
                    form.addRow(hint)
                del chain[depth:]
            else:
                chain = []
            chain.append(row.key)
            field = self._add_row(form, row, depth)
            for companion in row.companions:
                self._add_row(form, companion, depth)
            runs[-1][1].append((row, field))
            if depth:
                gated.append((row.key, field, hint))
            added += 1 + len(row.companions)
            if added >= 10:
                added = 0
                yield
        _hoist_choices(runs)
        self._bind_gates(group.key, section, form, runs, gated)
        return widget

    def _bind_gates(
        self,
        group: str,
        section: str,
        form: QFormLayout,
        runs: Sequence[tuple[SubgroupHeading, Sequence[tuple[SourceRow, QWidget]]]],
        gated: Sequence[tuple[str, QWidget, GateHint | None]],
    ) -> None:
        """Grey what waits: each dependent row, and each sub-group whose parent sits
        elsewhere (``settings_row_traits.GATED_BY`` and ``SUBGROUP_GATES``)."""

        for key, field, hint in gated:
            gate = GATED_BY[key]
            watch = self._gates.watch(gate, SETTINGS_BY_FIELD[gate.parent].control)
            if watch is None:
                continue
            self._gates.bind_row(form, field, watch, disabled_dependent=key in DEPENDENT_SETTINGS)
            if hint is not None:
                self._gates.bind_hint(hint, watch)
        for heading, members in runs:
            found = SUBGROUP_GATES.get((group, section, heading.subgroup.key))
            if found is None:
                continue
            watch = self._gates.watch(found, SETTINGS_BY_FIELD[found.parent].control)
            if watch is None:
                continue
            heading.set_uses(_setting_name(found.parent), self._gates.sentence(found))
            self._gates.bind_heading(heading, watch)
            for row, field in members:
                self._gates.bind_row(
                    form, field, watch, disabled_dependent=row.key in DEPENDENT_SETTINGS
                )

    def _status_strip(self, group_page: _GroupPage) -> StatusStrip | None:
        """C's status line: at most four tiles, one per switch of the group's essentials that
        other settings wait for; each opens its setting."""

        group = group_page.group
        sections = [section.key for section in group.sections]

        def order(parent: str) -> tuple[int, int]:
            place = placement(parent)
            return sections.index(place.section), place.position

        parents = sorted(
            (
                parent
                for parent in gate_parents()
                if parent != "recovery_limit_mode"
                and (place := placement(parent)).group == group.key
                and place.essential
                and place.section in sections
            ),
            key=order,
        )
        tiles: list[StatusTile] = []
        for parent in parents:
            control = self.find_control(SETTINGS_BY_FIELD[parent].control, build=False)
            if control is None or not group_page.page.isAncestorOf(control):
                continue
            tiles.append(
                StatusTile(
                    _setting_name(parent),
                    control,
                    subgroup_of(parent),
                    partial(self._open_from_tile, parent),
                )
            )
            if len(tiles) == STATUS_TILES:
                break
        return StatusStrip(tiles) if tiles else None

    def _open_from_tile(self, field: str) -> None:
        target = self.open_field(field)
        if target is not None:
            self.flash_row(target)

    def show_overview_settings(self, saved: UserSettings) -> None:
        for panel in self._overviews:
            panel.set_saved(saved)

    def stop_overviews(self) -> None:
        for panel in self._overviews:
            panel.stop()

    def _open_overview_row(self, row: Row) -> None:
        # Use the same incremental category build and cancellation as a search result.
        if row.field:
            reference = SETTINGS_BY_FIELD[row.field]
            index = GROUP_KEYS.index(reference.placement.group)
            self._navigate_to_result(self._deferred_search_entry(reference, index, ()))
        elif row.control:
            index = GROUP_KEYS.index(placement("@" + row.control).group)
            self._navigate_to_result(
                _SettingsSearchEntry(
                    group_caption(self._groups[index].group),
                    row.text,
                    index,
                    False,
                    None,
                    "",
                    "",
                    control=row.control,
                )
            )

    def flash_row(self, widget: QWidget) -> bool:
        """Tint the row that holds ``widget`` for a moment (0.8.60: a search result or a status
        tile opened it)."""

        node: QWidget | None = widget
        while node is not None and not isinstance(node, PanelForm):
            node = node.parentWidget()
        return node.flash(widget) if node is not None else False

    def _section_toggle(
        self, group: SettingsGroup, section: str, rows: list[SourceRow], advanced: QWidget
    ) -> QToolButton:
        toggle = QToolButton()
        toggle.setObjectName(advanced_toggle_name(group.key, section))
        toggle.setProperty("settingsAdvancedToggle", True)
        toggle.setProperty("actionIcon", "none")  # the disclosure arrow is its icon
        toggle.setCheckable(True)
        toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toggle.setArrowType(Qt.ArrowType.RightArrow)
        toggle.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if self.show_advanced:
            toggle.setChecked(True)
            toggle.setArrowType(Qt.ArrowType.DownArrow)
        count = sum(len(row.references) for row in rows)
        text = advanced_caption(group, count)
        toggle.setText(text)
        toggle.setAccessibleName(f"{section_caption(group.key, group.section(section))}: {text}")
        toggle.toggled.connect(lambda checked: _set_fold(toggle, advanced, checked))
        toggle.toggled.connect(
            lambda checked: self._advanced_opened(group.key, advanced) if checked else None
        )
        return toggle

    def _add_row(self, form: QFormLayout, row: SourceRow, depth: int = 0) -> QWidget:
        label, field = take_row(row)
        # 0.9.10: a field of several controls showed the window's ground as a black box here.
        for box in (field, *field.findChildren(QWidget)):
            if type(box) is QWidget:
                box.setProperty("settingsTransparent", True)
        if row.key in NOTE_ROWS and isinstance(field, QLabel):
            # 0.8.60: a note's sentences as bullet lines (its label stays inside, hidden).
            field = NoteBox(field)
        if row.spanning or label is None:
            form.addRow(field)
        else:
            if isinstance(label, QLabel):
                # The row's SettingsRowLabel comes with its info button or profile mark
                # (``_wrap_row_labels``), not with the window: one more widget a row, about 750.
                label.setWordWrap(True)
                if depth:
                    set_branch_depth(label, depth)
            form.addRow(label, field)
        # A plain container (a row of a box and its buttons) shows the group's card through it.
        widgets = (field, *field.findChildren(QWidget))
        for widget in widgets:
            if type(widget) is QWidget:
                _mark_transparent(widget)
            elif isinstance(widget, QComboBox):
                _let_shrink(widget)
        # A wrapping note or status (a long tool path) takes the width it is given, so the group
        # never needs a horizontal scroll bar; a word longer than that is cut, never the page.
        if isinstance(field, QLabel) and field.wordWrap():
            policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            # 0.8.58: its height still follows its width (a new policy dropped that, and a note
            # in the half-width controls column lost its last line).
            policy.setHeightForWidth(True)
            field.setSizePolicy(policy)
            field.setMinimumWidth(1)
        if isinstance(label, QLabel):
            for reference in row.references:
                self._row_labels[reference.field] = label
                self._title_fields.setdefault(label, []).append(reference.field)
                self._row_fields[reference.field] = row.fields
                self._form_editors[reference.field] = (form, field)
                if reference.field in self._unread_choices:
                    self._show_unread_choice(reference.field)
                control = (
                    field
                    if field.objectName() == reference.control
                    else field.findChild(QWidget, reference.control)
                )
                if control is not None:
                    describe_control(control, reference)
        for widget in widgets:
            if isinstance(widget, QComboBox):
                show_choice_value_in_tooltip(widget)
        return field

    # The key of the header's info buttons in ``_info_buttons`` (the groups use their index).
    _HEADER_INFO = -1

    def _prepare_info_buttons(self) -> None:
        """Describe every setting's control and set the header's tab order (the info buttons
        follow when their group is shown: ``install_info_buttons``)."""

        self._header_references = [
            reference for reference in SETTINGS_REFERENCE if reference.field in WORKSPACE_FIELDS
        ]
        # The header and the side column in reading order, so each info button below lands just
        # before its control: search, switch, documentation, profile, reset, groups.
        chain: tuple[QWidget, ...] = (
            self.search_box,
            self._clear_search or self.search_box,
            self.show_advanced_box,
            self._documentation_link,
            self.profile_combo,
            self.group_choice,
            self.group_index,
        )
        for before, after in pairwise(chain):
            if before is not after:
                QWidget.setTabOrder(before, after)
        for row in (self._switch_row, self._profile_row):
            install_setting_info(
                row, None, self.show_setting_details, self._header_references, buttons=False
            )

    def _info_forms(
        self, last: int
    ) -> Iterator[tuple[QWidget, list[SettingReference], QWidget | None]]:
        """Each form of the groups up to ``last``, in reading order, with its settings and the
        widget its first info button follows: each group follows the index (and the group before
        it); its Advanced forms follow the Advanced button, which comes after its essentials.
        Worked out when asked (a widget kept from earlier may have gone: an editable box's line
        edit is replaced when it changes)."""

        by_control = {reference.control: reference for reference in SETTINGS_REFERENCE}
        previous: QWidget | None = self.group_index
        for index, group in enumerate(self._groups[: last + 1]):
            # 0.8.60: the status tiles, after the header and before the group's rows.
            for tile in group.strip.tiles if group.strip is not None else ():
                if previous is not None:
                    QWidget.setTabOrder(previous, tile)
                previous = tile
            for card in group.sections.values():
                if card.link is not None:
                    if previous is not None:
                        QWidget.setTabOrder(previous, card.link)
                    previous = card.link
                for form_widget in (card.essentials, card.advanced):
                    if form_widget is None:
                        continue
                    if form_widget is card.advanced:
                        previous = card.toggle
                    references = [
                        by_control[name]
                        for name in _control_names(form_widget)
                        if name in by_control and by_control[name].field not in WORKSPACE_FIELDS
                    ]
                    yield form_widget, references, previous
                    # The essentials of every card come first. Advanced fields whose turn is still
                    # to come move behind their button then, away from whatever followed them.
                    if form_widget is card.essentials or id(form_widget) in self._info_done.get(
                        index, ()
                    ):
                        previous = last_tab_target(form_widget) or previous

    @property
    def setting_info_buttons(self) -> tuple[SettingInfoButton, ...]:
        """The info buttons added so far, in reading order: the header's, then each group's (a
        group's are added when it is first shown; ``install_info_buttons`` adds them now). A row
        whose informational adds nothing beyond its default has none (0.8.61,
        ``setting_info.row_has_info_button``)."""

        return tuple(
            button for key in sorted(self._info_buttons) for button in self._info_buttons[key]
        )

    def install_info_buttons(self, group: str | None = None) -> tuple[SettingInfoButton, ...]:
        """Add the info buttons of the header and of ``group`` (``None``: of every group) now,
        when they are not there yet; returns every button added so far.

        Settings adds a group's buttons when the group is first shown; tests and code that look
        a button up without showing its group call this first."""

        self._install_header_info()
        indexes = range(len(self._groups)) if group is None else (GROUP_KEYS.index(group),)
        for index in indexes:
            self.attach_group(index)
            self._install_group_info(index)
        return self.setting_info_buttons

    def _install_header_info(self) -> None:
        if self._HEADER_INFO in self._info_buttons:
            return
        buttons: list[SettingInfoButton] = []
        for row, before in (
            (self._switch_row, self._clear_search or self.search_box),
            (self._profile_row, self._documentation_link),
        ):
            buttons.extend(
                install_setting_info(
                    row,
                    None,
                    self.show_setting_details,
                    self._header_references,
                    previous_focus=before,
                    describe=False,
                )
            )
        self._info_buttons[self._HEADER_INFO] = tuple(buttons)
        form = self._profile_row.layout()
        if isinstance(form, QFormLayout):
            caption = form.labelForField(self.profile_combo)
            if caption is not None:
                caption.hide()

    # 0.8.35 (part QA): the Advanced info buttons added per event-loop turn, this long at most.
    INFO_TURN_SECONDS = 0.02

    def _install_group_info(self, index: int, *, essentials_only: bool = False) -> None:
        """Add group ``index``'s info buttons that are not there yet (``essentials_only``: those
        of its essential settings, as many forms as one turn has time for (0.9.10: Plex's forms
        together stood still for 0.5 s); the others follow a form per turn)."""

        if not 0 <= index < len(self._groups):
            return
        group = self._groups[index]
        done = self._info_done.setdefault(index, set())
        visible = {
            id(form) for form in (*group.forms, *group.advanced_forms) if not form.isHidden()
        }
        own = {id(form) for form in (*group.forms, *group.advanced_forms)}
        if len(done) >= len(own) and index in self._info_buttons:
            return
        deadline = time.perf_counter() + self.INFO_TURN_SECONDS if essentials_only else None
        for form_widget in (*group.forms, *group.advanced_forms):
            key = id(form_widget)
            if key in done or (essentials_only and key not in visible):
                continue
            self._install_one_form(index, form_widget, deadline=deadline)
            if deadline is not None and time.perf_counter() >= deadline:
                break
        if essentials_only and len(done) < len(own) and index not in self._info_waiting:
            self._info_waiting.append(index)
            self._info_timer.start()

    def _advanced_opened(self, key: str, form: QWidget) -> None:
        if not self._info_started:
            return
        index = GROUP_KEYS.index(key)
        if id(form) not in self._info_done.get(index, ()):
            self._install_one_form(index, form)

    def _install_waiting_info(self) -> None:
        """The missing info buttons of the groups shown so far, a form at a time."""

        deadline = time.perf_counter() + self.INFO_TURN_SECONDS
        while self._info_waiting:
            index = self._info_waiting[0]
            group = self._groups[index]
            done = self._info_done.setdefault(index, set())
            every = (*group.forms, *group.advanced_forms)
            left = [form for form in every if id(form) not in done]
            if not left:
                self._info_waiting.pop(0)
                continue
            self._install_one_form(index, left[0], deadline=deadline)
            if time.perf_counter() >= deadline:
                break
        if self._info_waiting:
            self._info_timer.start()

    def _install_one_form(
        self, index: int, form: QWidget, *, deadline: float | None = None
    ) -> None:
        key = id(form)
        steps = self._info_steps.get(key)
        if steps is None:
            steps = self._info_steps[key] = self._form_info_steps(index, form)
        for _ in steps:
            if deadline is not None and time.perf_counter() >= deadline:
                return
        self._info_steps.pop(key, None)
        self._info_done.setdefault(index, set()).add(key)
        self._group_watches[index].schedule()

    def _form_info_steps(self, index: int, form: QWidget) -> Iterator[None]:
        for form_widget, references, previous in self._info_forms(index):
            if form_widget is not form:
                continue
            layout = form.layout()
            if not isinstance(layout, QFormLayout):
                return
            for row in range(layout.rowCount()):
                title = form_row_widget(layout, row, QFormLayout.ItemRole.LabelRole)
                if isinstance(title, QLabel) and not isinstance(title, SettingsRowLabel):
                    self._wrap_row_label(layout, title)
                    yield
            for button in setting_info_steps(
                form,
                None,
                self.show_setting_details,
                references,
                previous_focus=previous,
                describe=False,
                summaries=True,
                lead=self._divider_lead(index, form),
            ):
                if button is not None:
                    self._info_buttons[index] = (*self._info_buttons.get(index, ()), button)
                yield
            self._gates.apply_form(layout)
            return

    # -- the names and controls columns (0.8.58) -------------------------------------------------

    def _divider_lead(self, index: int, form_widget: QWidget) -> ColumnDivider | None:
        """Make ``form_widget``'s divider (with the form's info buttons); the group's first
        form's divider takes the focus by Tab just before that form's first info button
        (``install_setting_info``'s ``lead``), the others are reached by pointer: one keyboard
        stop a group is enough, they move together."""

        group = self._groups[index]
        divider = group.dividers.get(id(form_widget))
        if divider is None:
            divider = ColumnDivider(form_widget)
            divider.hide()
            divider.dragged.connect(lambda width, i=index: self._drag_divider(i, width))
            divider.stepped.connect(lambda step, i=index: self._step_divider(i, step))
            divider.reset_requested.connect(self.reset_column_widths)
            group.dividers[id(form_widget)] = divider
            if group.forms and form_widget is group.forms[0]:
                divider.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        return divider if divider.focusPolicy() & Qt.FocusPolicy.TabFocus else None

    def column_dividers(self, key: str | None = None) -> tuple[ColumnDivider, ...]:
        """The dividers of group ``key`` (the shown group when None) made so far."""

        index = GROUP_KEYS.index(key) if key is not None else self.group_stack.currentIndex()
        if not 0 <= index < len(self._groups):
            return ()
        return tuple(self._groups[index].dividers.values())

    @property
    def description_share(self) -> float | None:
        """The names column's share of the width a form has for its two columns; None: each
        group's column fits its widest name or description (0.8.59)."""

        return self._description_share

    @property
    def remembered_description_share(self) -> float | None:
        """The share the user chose by moving the divider; None: the fitted default."""

        return self._description_share

    def set_description_share(self, share: object) -> None:
        """Show the remembered share (None, or a value out of bounds: the fitted default); no
        signal."""

        self._description_share = valid_share(share)
        self._realign_current()

    def reset_column_widths(self) -> None:
        """Reset column widths: the fitted default again, remembered as such."""

        self._description_share = None
        self._realign_current()
        self._share_save_timer.start()

    def flush_share_save(self) -> None:
        """Window close: a divider position waiting for its save delay is sent now."""

        if self._share_save_timer.isActive():
            self._share_save_timer.stop()
            self.description_share_changed.emit(self._description_share)

    def _set_share(self, share: float) -> None:
        share = clamp_share(share)
        if self._description_share is not None and abs(share - self._description_share) < 1e-6:
            return
        self._description_share = share
        self._realign_current()
        self._share_save_timer.start()

    def _usable_width(self, index: int) -> int:
        """The width of both columns (the gap between them left out) in group ``index``."""

        group = self._groups[index]
        forms = [form for form in group.forms if isinstance(form.layout(), QFormLayout)]
        if not forms:
            return 0
        layout = cast(QFormLayout, forms[0].layout())
        room = form_room(forms[0], group.page, group.scroll.viewport().width())
        return room - max(layout.horizontalSpacing(), 0)

    def _drag_divider(self, index: int, width: int) -> None:
        usable = self._usable_width(index)
        if usable > 0:
            self._set_share(width / usable)

    def _step_divider(self, index: int, step: int) -> None:
        usable = self._usable_width(index)
        current = next(iter(self._groups[index].dividers.values()), None)
        if usable > 0 and current is not None and current.column > 0:
            self._set_share((current.column + step) / usable)

    def _realign_current(self) -> None:
        index = self.group_stack.currentIndex()
        if 0 <= index < len(self._groups) and self._groups[index].attached:
            self._align_group(self._groups[index], settle=True)

    def _align_settled(self, group: _GroupPage, resized: bool = False) -> int:
        if resized and (self._resize_timer.isActive() or self._width_timer.isActive()):
            # The workspace will align this same group at its final viewport width.
            return group.column.width if group.column is not None else 0
        return self._align_group(group, settle=True, resized=resized)

    def _align_group(
        self, group: _GroupPage, *, settle: bool = False, resized: bool = False
    ) -> int:
        """Lay out ``group``'s names column and controls (``align_label_column``) and put its
        dividers at the column's edge (hidden in the narrow layout). ``settle``: a shown group's
        forms, cards and page take their new heights now (a moved divider follows the pointer,
        and no row shows a height from before for a turn). ``resized`` (0.8.61): only the
        width changed since the last alignment; a names column that keeps its width there
        (``keeps_width``) leaves everything as Qt's resize laid it out."""

        fit = group.column
        if (
            resized
            and fit is not None
            and not self._narrow
            and group.scroll.isVisible()
            and keeps_width(group, group.scroll.viewport().width(), self.description_share)
        ):
            if settle and group.unsettled:
                # An alignment since the last settle (a group opened, a row's label made) left
                # its rows to Qt's next turns: they take their heights now, as before.
                self._settle(group, fit.width)
            return fit.width
        viewport: int | None = None
        if not group.scroll.isVisible():
            # Not shown yet: its size is stale until it is (aligned again on its Show).
            scroll_bar = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
            viewport = self.group_stack.width() - 2 * group.scroll.frameWidth() - scroll_bar
        width = align_label_column(
            group, self.description_share, narrow=self._narrow, viewport_width=viewport
        )
        if settle and group.scroll.isVisible():
            self._settle(group, width)
        else:
            group.unsettled = True
            for divider in group.dividers.values():
                divider.place(width, shown=width > 0)
        return width

    @staticmethod
    def _settle(group: _GroupPage, width: int) -> None:
        """The shown group's forms, cards and page take their heights now, and its dividers
        their places beside the rows (0.8.61: only the group's own layout requests, children
        before parents)."""

        settle_layout_requests(group.scroll)
        group.unsettled = False
        for divider in group.dividers.values():
            divider.place(width, shown=width > 0)

    def column_widths(self, key: str | None = None) -> tuple[int, int]:
        """The shown widths of group ``key``'s names column and controls column (the shown
        group when None): (0, 0) in the narrow layout."""

        index = GROUP_KEYS.index(key) if key is not None else self.group_stack.currentIndex()
        if self._narrow or not 0 <= index < len(self._groups):
            return (0, 0)
        if GROUP_KEYS[index] == "inbox" and self.inbox_panel is not None:
            # The old form still holds the values, but only the folder panel is laid out.
            return cast(tuple[int, int], self.inbox_panel.column_widths())
        for form_widget in self._groups[index].forms:
            form = form_widget.layout()
            if not isinstance(form, QFormLayout):
                continue
            for label, _field in _form_rows(form):
                if label is not None and not label.isHidden():
                    room = form.contentsRect().width()
                    names = label.width()
                    return (names, room - max(form.horizontalSpacing(), 0) - names)
        return (0, 0)

    def _row_label(self, field: str) -> SettingsRowLabel | None:
        """The ``SettingsRowLabel`` of ``field``'s row, made now when the row has none yet."""

        label = self._row_labels.get(field)
        if label is None or isinstance(label, SettingsRowLabel):
            return label
        entry = self._form_editors.get(field)
        return None if entry is None else self._wrap_row_label(entry[0], label)

    def _wrap_row_label(self, form: QFormLayout, title: QLabel) -> SettingsRowLabel:
        row, _role = cast(tuple[int, QFormLayout.ItemRole], form.getWidgetPosition(title))
        hidden = title.isHidden() and title.testAttribute(
            Qt.WidgetAttribute.WA_WState_ExplicitShowHide
        )
        # The names column's width goes to the new label (align_label_column); the title takes
        # the label's width inside it.
        column = title.minimumWidth() if title.minimumWidth() == title.maximumWidth() else 0
        title.setMinimumSize(0, 0)
        title.setMaximumWidth(_WIDGET_SIZE_MAX)
        depth = branch_depth(title)
        label = SettingsRowLabel(title)  # takes the title out of the form
        if depth:
            label.set_branch(depth)  # 0.8.60: a dependent's indent moves to its new label
        described = title.property(ROW_DESCRIPTION_PROPERTY)
        if isinstance(described, str) and described:
            label.add_description(described)  # 0.8.61: a row with no setting of its own
        if column > 0:
            label.setFixedWidth(column)
        if hidden:
            title.hide()
        form.setWidget(row, QFormLayout.ItemRole.LabelRole, label)
        holder = form.parentWidget()
        if holder is not None and holder.isVisible():
            label.show()  # added to a shown form: Qt would show it a turn later
        group = self._source_group.get(title)
        if group is not None:
            self._source_group[label] = group  # its info button and mark are in the group
            if 0 <= group < len(self._groups):
                self._groups[group].column = None  # 0.8.61: measured in full next time
        for field in self._title_fields.pop(title, ()):
            self._row_labels[field] = label
        return label

    def _group_shown(self, index: int) -> None:
        if not self.isVisible() or not 0 <= index < len(self._groups):
            return
        group = self._groups[index]
        if not group.attached:
            if group.build is None:
                self._begin_group_page(group, progressive=True)
            self._group_build_timer.start()
            return
        if self._info_started:
            self._install_group_info(index, essentials_only=self.progressive_info)

    def _build_group_turn(self) -> None:
        # Build only the displayed group. Another group picks up at the same row when reopened.
        index = self.group_stack.currentIndex()
        if not self.isVisible() or not 0 <= index < len(self._groups):
            return
        group = self._groups[index]
        build = group.build
        if build is None:
            return
        try:
            next(build)
        except StopIteration:
            self._group_built(index)
        else:
            self._group_build_timer.start()

    def _group_built(self, index: int) -> None:
        group = self._groups[index]
        group.build = None
        group.attached = True
        self._wide_need = None
        if self.group_stack.currentIndex() == index and self.isVisible():
            self._group_shown(index)
            # 0.9.10: its columns stand before it is first painted. Left to the timer, the rows
            # could show once at other heights and then jump under the pointer.
            self._align_group(group, settle=True)
            self._width_timer.start()
            pending = self._pending_search
            if pending is not None and pending.group_index == index:
                self._pending_search = None
                self._focus_search_result(pending)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        # Explicit navigation can open the exact field before the queued initial layout.
        self._info_started = True
        self._show_timer.start()

    def _prepare_visible(self) -> None:
        if not self.isVisible():
            return
        # 0.8.x (faster start-up): the first open adds the header's and the shown group's info
        # buttons (another group's follow when it is shown). 0.8.35 (part QA): in the desktop
        # application its Advanced ones follow a form per turn (``progressive_info``).
        self._install_header_info()
        self._group_shown(self.group_stack.currentIndex())
        if self._callbacks.read_named_baseline is not None:
            self._callbacks.read_named_baseline()
        self._follow_width()

    # -- category pages -------------------------------------------------------------------

    def attach_group(self, index: int) -> bool:
        """Build and attach a category's forms the first time the category is opened."""

        if not 0 <= index < len(self._groups):
            return False
        group = self._groups[index]
        if group.attached:
            return False
        build = group.build
        if build is None:
            build = self._begin_group_page(group, progressive=False)
        for _ in build:
            pass
        self._group_built(index)
        return True

    @property
    def groups_attached(self) -> bool:
        """Whether every category's page has been built."""

        return all(group.attached for group in self._groups)

    # -- groups -------------------------------------------------------------------------------

    def forms(self) -> tuple[QWidget, ...]:
        """Every section form of every group, essentials and advanced, in display order."""

        for index in range(len(self._groups)):
            self.attach_group(index)
        return self.edit_surfaces()[1:]

    def edit_surfaces(self) -> tuple[QWidget, ...]:
        """Roots holding editors, including those still in their source forms."""

        return (
            self._legacy_holder,
            *(form for group in self._groups for form in (*group.forms, *group.advanced_forms)),
        )

    def page(self, index: int) -> QWidget | None:
        """The page of group ``index`` (in ``SETTINGS_GROUPS`` order; the stack holds its
        scroll area)."""

        if not 0 <= index < len(self._groups):
            return None
        self.attach_group(index)
        return self._groups[index].page

    def group_page(self, key: str) -> QWidget | None:
        return self.page(GROUP_KEYS.index(key)) if key in GROUP_KEYS else None

    def advanced_toggle(self, key: str, section: str) -> QToolButton:
        """The Advanced control of a section with additional settings."""

        index = GROUP_KEYS.index(key)
        self.attach_group(index)
        toggle = self._groups[index].sections[section].toggle
        if toggle is None:
            raise KeyError(section)
        return toggle

    def current_group(self) -> str:
        index = self.group_stack.currentIndex()
        return GROUP_KEYS[index] if 0 <= index < len(GROUP_KEYS) else GROUP_KEYS[0]

    def open_group(self, key: str) -> QWidget | None:
        """Show group ``key`` (unknown keys are ignored)."""

        if key not in GROUP_KEYS:
            return None
        index = GROUP_KEYS.index(key)
        if self.group_index.currentRow() != index:
            self.group_index.setCurrentRow(index)
        self.attach_group(index)
        self._align_group(self._groups[index])
        self.group_stack.setCurrentIndex(index)
        return self._groups[index].page

    def _group_chosen(self, index: int) -> None:
        if self._pending_search is not None and self._pending_search.group_index != index:
            self._pending_search = None
        self._refresh_category_icons()
        if index != self.group_stack.currentIndex():
            if self.search_results.isHidden():
                self.search_status.clear()
            self._close_inspector(return_focus=False)
        if 0 <= index < len(self._groups):
            if self.isVisible() and self._groups[index].attached:
                self._align_group(self._groups[index])
            self.group_stack.setCurrentIndex(index)
            if self.group_choice.currentIndex() != index:
                self.group_choice.blockSignals(True)
                self.group_choice.setCurrentIndex(index)
                self.group_choice.blockSignals(False)

    def _group_of(self, widget: QWidget) -> int:
        node: QWidget | None = widget
        while node is not None and node is not self:
            index = self._source_group.get(node)
            if index is not None:
                return index
            node = node.parentWidget()
        return -1

    def _open_widget(self, widget: QWidget) -> int:
        """Open the group that holds ``widget`` and unfold its Advanced when it is there."""

        index = self._group_of(widget)
        if index < 0:
            return index
        group = self._groups[index]
        self.open_group(group.group.key)
        for card in group.sections.values():
            if card.advanced is not None and card.advanced.isAncestorOf(widget):
                if card.toggle is not None and not card.toggle.isChecked():
                    card.toggle.setChecked(True)
                    # The fold gets its geometry now so scrolling lands on its focused row.
                    for _pass in range(2):
                        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
                break
        return index

    @property
    def show_advanced(self) -> bool:
        return self.show_advanced_box.isChecked()

    def set_show_advanced(self, shown: bool) -> None:
        """Set Always show advanced from the saved settings (no callback)."""

        self.show_advanced_box.blockSignals(True)
        self.show_advanced_box.setChecked(shown)
        self.show_advanced_box.blockSignals(False)
        self._apply_show_advanced(shown)

    def _show_advanced_toggled(self, shown: bool) -> None:
        self._apply_show_advanced(shown)
        if self._callbacks.show_advanced_changed is not None:
            self._callbacks.show_advanced_changed(shown)

    def _apply_show_advanced(self, shown: bool) -> None:
        for group in self._groups:
            for card in group.sections.values():
                if card.toggle is not None:
                    card.toggle.setChecked(shown)

    # -- the profile card and the marks -------------------------------------------------------

    def set_profile(self, key: str) -> None:
        """Show ``key`` as the chosen profile (no callback)."""

        index = self.profile_combo.findData(key)
        self.profile_combo.blockSignals(True)
        self.profile_combo.setCurrentIndex(max(index, 0))
        self.profile_combo.blockSignals(False)

    def _profile_activated(self, index: int) -> None:
        key = self.profile_combo.itemData(index)
        if isinstance(key, str) and self._callbacks.change_profile is not None:
            self._callbacks.change_profile(key)

    def _reset_all_to_profile(self) -> None:
        if self._changed_from_profile and self._callbacks.reset_to_profile is not None:
            self._callbacks.reset_to_profile(self._changed_from_profile)

    def _reset_row(self, fields: tuple[str, ...]) -> None:
        if not self._read_only and self._callbacks.reset_to_profile is not None:
            self._callbacks.reset_to_profile(fields)

    def _show_list(self, *, compare: bool) -> None:
        if compare and self._callbacks.refresh_comparison is not None:
            self._callbacks.refresh_comparison()
        if compare and (self._comparison_invalid or not self._changed_from_profile):
            return
        self._close_inspector(return_focus=False)
        if self.setting_list is None:
            self.setting_list = SettingsList(self)
        self.setting_list.present(compare=compare)

    @property
    def lists_writable(self) -> bool:
        return not self._read_only

    def toggle_pin(self, field: str) -> bool:
        if self._read_only or field not in self.pinnable:
            return False
        pins = self.pinned_fields
        updated = tuple(key for key in pins if key != field) if field in pins else (*pins, field)
        if self._callbacks.save_pins is None or not self._callbacks.save_pins(updated):
            return False
        self.pinned_fields = updated
        return True

    def comparison_values(self, field: str) -> tuple[str, str]:
        return self._saved_values.get(field, ""), self._profile_values.get(field, "")

    def reset_difference(self, field: str) -> None:
        if not self._comparison_invalid and field in self._changed_from_profile:
            self._reset_row((field,))

    def show_profile_state(
        self,
        key: str,
        changed: Iterable[str],
        profile_values: Mapping[str, str],
        *,
        saved_values: Mapping[str, str] | None = None,
        name: str | None = None,
    ) -> None:
        """The chosen profile ``key``, the settings ``changed`` from it and each one's profile
        value as Settings shows it: the card's count and every row's mark."""

        changed_fields = tuple(
            field
            for field in changed
            if field in self.pinnable and (name is not None or field not in WORKSPACE_FIELDS)
        )
        self._changed_from_profile = changed_fields
        self._profile_values = dict(profile_values)
        if saved_values is not None:
            self._saved_values = saved_values
        self._named_profile = name
        if key != self.profile_combo.currentData():
            self.set_profile(key)
        count = len(changed_fields)
        display_name = name or self.profile_combo.currentText() or "the profile"
        self.profile_change_count.setText(
            f"{count:,} setting{'' if count == 1 else 's'} differ from {display_name}"
            if count and name is not None
            else f"{count:,} setting{'' if count == 1 else 's'} changed from it"
            if count
            else f"Every setting matches {display_name}"
        )
        if self._comparison_invalid:
            self.profile_change_count.setText(places.INVALID())
        self.profile_combo.caption = (
            places.INVALID()
            if self._comparison_invalid
            else places.PROFILE_COUNT(name=display_name, n=count)
        )
        self.profile_combo.setAccessibleDescription(self.profile_combo.caption)
        self.profile_combo.setToolTip(
            self.profile_combo.caption + "\n" + self.profile_change_count.text()
        )
        self.profile_combo.update()
        caption = self.profile_change_count.text()
        self.profile_change_count.setAccessibleName(f"{places.DIFFERENCES()} · {caption}")
        self.profile_change_count.setToolTip(caption + "\n" + places.COMPARE_TIP())
        self.profile_change_count.setEnabled(bool(count) and not self._comparison_invalid)
        self._fit_side_column()
        if self.setting_list is not None and self.setting_list.isVisible():
            self.setting_list.refresh()
        self.profile_reset_button.setEnabled(bool(count) and not self._read_only)
        self.profile_reset_button.setText(
            f"Reset {count:,} to the profile" if count else "Reset all to the profile"
        )
        marked_rows: set[int] = set()
        for field in changed_fields:
            label = self._row_label(field)
            if label is None:
                continue
            marked_rows.add(id(label))
            mark = self._mark_for(field, label)
            values = [
                profile_values.get(name, "") for name in mark.fields if name in changed_fields
            ]
            mark.show_profile_value(", ".join(value for value in values if value) or "—")
        for mark in self._marks.values():
            parent = mark.parentWidget()
            if parent is None or id(parent) not in marked_rows:
                mark.hide_mark()

    def _mark_for(self, field: str, label: SettingsRowLabel) -> ProfileMark:
        fields = self._row_fields.get(field, (field,))
        key = fields[0]
        mark = self._marks.get(key)
        if mark is None:
            reference = next(
                (item for item in SETTINGS_REFERENCE if item.field == key),
                None,
            )
            topic = reference.topic if reference is not None else label.text()
            mark = ProfileMark(label, fields, topic)
            mark.setEnabled(not self._read_only)
            mark.reset_requested.connect(self._reset_row)
            self._marks[key] = mark
        return mark

    def profile_mark(self, field: str) -> ProfileMark | None:
        """The mark of ``field``'s row, once it was shown."""

        fields = self._row_fields.get(field, (field,))
        return self._marks.get(fields[0])

    @property
    def changed_from_profile(self) -> tuple[str, ...]:
        return self._changed_from_profile

    # -- the save bar -------------------------------------------------------------------------

    def _build_save_bar(self, callbacks: SettingsCallbacks) -> QFrame:
        bar = QFrame()
        bar.setObjectName("settingsSaveBar")
        bar.setAccessibleName("Unsaved changes")
        bar_layout = QVBoxLayout(bar)
        bar_layout.setContentsMargins(4, 10, 4, 10)
        bar_layout.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.unsaved_summary = QLabel("")
        self.unsaved_summary.setObjectName("settingsUnsavedSummary")
        self.unsaved_summary.setProperty("typeStyle", "bodyStrong")
        row.addWidget(self.unsaved_summary)
        self.unsaved_preview = _ElidedLabel()
        self.unsaved_preview.setObjectName("settingsUnsavedPreview")
        self.unsaved_preview.setProperty("typeStyle", "caption")
        row.addWidget(self.unsaved_preview, 1)
        if callbacks.try_rules is not None:
            trial = QPushButton(words.TRY_TITLE())
            trial.setObjectName("tryRulesButton")
            trial.setAccessibleName(words.TRY_TITLE())
            trial.setToolTip(words.TRY_HELP())
            trial.setMinimumSize(24, 24)
            trial.clicked.connect(callbacks.try_rules)
            row.addWidget(trial)
        self.unsaved_review_button = QToolButton()
        self.unsaved_review_button.setObjectName("settingsUnsavedReviewButton")
        self.unsaved_review_button.setCheckable(True)
        # Its words always show (the window's action icons would otherwise leave only an icon).
        self.unsaved_review_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.unsaved_review_button.setText("Review changes")
        self.unsaved_review_button.setToolTip("List every unsaved change, old value to new.")
        self.unsaved_review_button.toggled.connect(self._show_change_list)
        row.addWidget(self.unsaved_review_button)
        self.discard_button = QPushButton("Discard")
        self.discard_button.setObjectName("discardSettingsButton")
        # 0.8.36 (V-05): their names picked the Settings gear; each gets its own glyph.
        self.discard_button.setProperty("actionIcon", "undo")
        self.discard_button.setToolTip("Put every setting back to its saved value.")
        self.discard_button.clicked.connect(self._discard)
        row.addWidget(self.discard_button)
        self.save_button = QPushButton("Save")
        self.save_button.setObjectName("saveSettingsButton")
        self.save_button.setProperty("actionIcon", "check")
        self.save_button.setProperty("kind", "primary")
        self.save_button.setToolTip(
            "Validate and save these settings locally (Ctrl+Return or Ctrl+Enter). "
            "Secrets are never stored here."
        )
        self.save_button.clicked.connect(callbacks.save_settings)
        row.addWidget(self.save_button)
        # Save feedback stays visible after a successful save dismisses the draft bar.
        self.save_status = QLabel("")
        self.save_status.setObjectName("settingsSaveStatus")
        self.save_status.setAccessibleName("Settings save result")
        self.save_status.hide()
        bar_layout.addLayout(row)
        self.unsaved_list = QListWidget()
        self.unsaved_list.setObjectName("settingsUnsavedChangesList")
        self.unsaved_list.setAccessibleName("Unsaved changes, old value to new")
        self.unsaved_list.setToolTip("Choose a change to go to its setting.")
        self.unsaved_list.setMaximumHeight(160)
        self.unsaved_list.itemActivated.connect(self._open_change)
        self.unsaved_list.itemClicked.connect(self._open_change)
        self.unsaved_list.hide()
        bar_layout.addWidget(self.unsaved_list)
        self.save_bar = bar
        return bar

    def stage_save_bar_sample(self) -> Callable[[], None] | None:
        """Show the tour how to save when there is no real draft to display."""
        if not self.save_bar.isHidden():
            return None
        sample = self._save_bar_sample
        if sample is None:
            sample = QFrame(self)
            sample.setObjectName("settingsSaveBarSample")
            sample.setAccessibleName("Example of the Settings save bar")
            row = QHBoxLayout(sample)
            row.addWidget(QLabel("Example unsaved change"))
            row.addWidget(QLabel("Scan batch size from 500 to 750"), 1)
            for label in ("Discard", "Save"):
                button = QPushButton(label)
                button.setEnabled(False)
                row.addWidget(button)
            cast(QVBoxLayout, self.layout()).addWidget(sample)
            self._save_bar_sample = sample
        sample.show()

        def remove() -> None:
            if isValid(sample):
                sample.hide()

        return remove

    def show_pending(
        self,
        changes: Sequence[PendingChange],
        problem: str = "",
        *,
        invalid_field: str | None = None,
    ) -> None:
        """The unsaved changes (old → new, in Settings' words); ``problem`` names a value that
        cannot be saved as it is."""

        self._pending = tuple(changes)
        self._comparison_invalid = bool(problem)
        self._show_inline_validation(invalid_field, problem)
        self._show_category_state(changes, invalid_field)
        count = len(self._pending)
        if (count or problem) and self.save_status.property("tone") == "ok":
            self.save_status.clear()
            self.save_status.setToolTip("")
            self.save_status.setAccessibleDescription("")
            self.save_status.hide()
        if count:
            self.unsaved_summary.setText(f"{count:,} unsaved change{'' if count == 1 else 's'}")
        elif problem:
            self.unsaved_summary.setText("A value cannot be saved yet")
        else:
            self.unsaved_summary.setText("No unsaved changes")
        preview = [change.text for change in self._pending[:_PREVIEW_CHANGES]]
        if count > _PREVIEW_CHANGES:
            preview.append(f"and {count - _PREVIEW_CHANGES:,} more")
        if problem:
            preview.insert(0, problem)
        self.unsaved_preview.set_full_text(" · ".join(preview))
        self.unsaved_list.clear()
        for change in self._pending:
            item = QListWidgetItem(change.text)
            item.setData(Qt.ItemDataRole.UserRole, change.field)
            self.unsaved_list.addItem(item)
        self.unsaved_review_button.setVisible(count > _PREVIEW_CHANGES)
        if count <= _PREVIEW_CHANGES and self.unsaved_review_button.isChecked():
            self.unsaved_review_button.setChecked(False)
        self.discard_button.setEnabled(bool(count) and not self._read_only)
        self.save_button.setText(
            f"Save {count:,} change{'' if count == 1 else 's'}" if count else "Save"
        )
        self.save_bar.setProperty("pending", bool(count))
        self.save_bar.setVisible(bool(count) or bool(problem))
        _repolish(self.save_bar)

    def show_unread_choices(self, choices: dict[str, list[str]]) -> None:
        """These notices follow committed choices, independently of profile differences."""
        from beatneat.ui import messages_pages as messages

        self._unread_choices = {
            field: text()
            for group, text in (
                ("default", messages.UNREAD_DEFAULT),
                ("partial", messages.UNREAD_PART),
                ("careful", messages.UNREAD_CAREFUL),
                ("kept_lists", messages.UNREAD_LIST),
            )
            for field in choices.get(group, ())
        }
        self.confirmed_choices.intersection_update(self._unread_choices)
        for field in self._unread_rows.keys() | self._unread_choices.keys():
            self._show_unread_choice(field)

    @property
    def mirror_unread(self) -> bool:
        """Whether the saved MusicBrainz mirror address can't be read and wasn't edited here."""
        mirror = "musicbrainz_mirror_url"
        return mirror in self._unread_choices and mirror not in self.confirmed_choices

    def _show_unread_choice(self, field: str) -> None:
        if field not in self._form_editors:
            return
        text = self._unread_choices.get(field)
        line = self._unread_rows.get(field)
        if not text:
            if line is not None:
                line.hide()
            return
        if line is None:
            form, editor = self._form_editors[field]
            row, _role = cast(tuple[int, QFormLayout.ItemRole], form.getWidgetPosition(editor))
            if row < 0:
                return
            line = QLabel()
            line.setObjectName("settingsUnreadChoice")
            line.setWordWrap(True)
            line.setTextFormat(Qt.TextFormat.PlainText)
            form.insertRow(row + 1, line)
            self._unread_rows[field] = line
            self._watch_unread_choice(field, editor)
        line.setText(text)
        line.setAccessibleName(text)
        line.show()

    def _watch_unread_choice(self, field: str, editor: QWidget) -> None:
        """A user can pick the displayed value. Populating a control is never a choice."""
        name = SETTINGS_BY_FIELD[field].control
        control = editor if editor.objectName() == name else editor.findChild(QWidget, name)

        def chosen() -> None:
            if field in self._unread_choices:
                self.confirmed_choices.add(field)
                self.unread_choice_edited.emit()

        if isinstance(control, QAbstractButton) and control.isCheckable():
            control.clicked.connect(chosen)
        elif isinstance(control, QComboBox):
            control.activated.connect(chosen)
        elif isinstance(control, QLineEdit):
            control.textEdited.connect(chosen)
        elif isinstance(control, (QSpinBox, QDoubleSpinBox)):
            control.valueChanged.connect(lambda: chosen() if control.hasFocus() else None)
        elif isinstance(control, QPlainTextEdit):
            control.textChanged.connect(lambda: chosen() if control.hasFocus() else None)

    def _show_inline_validation(self, field: str | None, problem: str) -> None:
        previous = self._invalid_field
        if previous is not None and previous != field:
            previous_label = self._validation_rows.get(previous)
            widget = self.find_control(SETTINGS_BY_FIELD[previous].control)
            if previous_label is not None:
                previous_label.hide()
            if widget is not None:
                clear_invalid(widget)
        field = field if field in SETTINGS_BY_FIELD else None
        self._invalid_field = field
        self._value_problem = problem if field is not None else ""
        if self._inspector is not None:
            self._inspector.show_problem(field, problem)
        if field is None or field not in self._form_editors or not problem:
            return
        reference = SETTINGS_BY_FIELD[field]
        widget = self.find_control(reference.control)
        if widget is not None:
            mark_invalid(widget, problem)
        line = self._validation_rows.get(field)
        if line is None:
            form, _editor = self._form_editors[field]
            row, _role = cast(
                tuple[int, QFormLayout.ItemRole],
                form.getWidgetPosition(self._row_labels[field]),
            )
            if row < 0:
                return
            line = QLabel()
            line.setObjectName("settingsInlineValidation")
            line.setProperty("settingsValidation", True)
            line.setTextFormat(Qt.TextFormat.PlainText)
            line.setWordWrap(True)
            form.insertRow(row + 1, line)
            self._validation_rows[field] = line
        line.setText(problem)
        line.show()

    @property
    def pending_changes(self) -> tuple[PendingChange, ...]:
        return self._pending

    def set_read_only(self, read_only: bool) -> None:
        """Safe Mode: nothing can be saved, discarded or reset."""

        self._read_only = read_only
        if self.setting_list is not None and self.setting_list.isVisible():
            self.setting_list.refresh()
        if self._inspector is not None:
            self._inspector.reset_button.setEnabled(not read_only)
        self.save_button.setEnabled(not read_only)
        self.discard_button.setEnabled(bool(self._pending) and not read_only)
        self.profile_reset_button.setEnabled(bool(self._changed_from_profile) and not read_only)
        for mark in self._marks.values():
            mark.setEnabled(not read_only)

    def _show_change_list(self, shown: bool) -> None:
        self.unsaved_list.setVisible(shown)
        self.unsaved_review_button.setText("Hide changes" if shown else "Review changes")

    def _discard(self) -> None:
        if self._callbacks.discard_settings is not None:
            self._callbacks.discard_settings()

    def _save_from_shortcut(self) -> None:
        if self._read_only:
            self.save_status.setText("Not saved · Safe Mode")
            self.save_status.show()
        elif self.save_button.isEnabled():
            self.save_button.click()

    def _open_change(self, item: QListWidgetItem) -> None:
        field = item.data(Qt.ItemDataRole.UserRole)
        if field == NAMED_PROFILE_CHANGE and self._callbacks.open_named_profiles is not None:
            self._callbacks.open_named_profiles()
        elif isinstance(field, str):
            self.open_field(field)

    # -- search -------------------------------------------------------------------------------

    def _build_search_entries(
        self, category_rows: list[tuple[SourceRow, int, bool, str]]
    ) -> tuple[_SettingsSearchEntry, ...]:
        entries: list[_SettingsSearchEntry] = []
        header = collect_rows(
            (
                ("appearance_diagnostics", self._switch_row),
                ("appearance_diagnostics", self._profile_row),
            ),
            self._header_references,
        )
        sources: list[tuple[SourceRow, int, bool, str]] = [
            (row, -1, False, "Settings") for row in header
        ]
        sources.extend(category_rows)
        for row, group_index, advanced, section in sources:
            label, field = row.label, row.field
            path = subgroup_path(row.key) if group_index >= 0 else ""
            if isinstance(field, DeferredSettingsRows):
                entries.extend(
                    self._deferred_search_entry(
                        reference, group_index, field.search_terms.get(reference.field, ())
                    )
                    for reference in row.references
                )
                entries.extend(
                    _SettingsSearchEntry(
                        section=section,
                        topic=title,
                        group_index=group_index,
                        advanced=advanced if display.advanced is None else display.advanced,
                        target=None,
                        searchable_text=" ".join(
                            (section, display.topic, display.description)
                            + ((title,) if title != display.topic else ())
                        ).casefold(),
                        description=display.description,
                        title_text=title.casefold(),
                        control=display.control,
                        path=subgroup_path(f"@{display.control}") or path,
                    )
                    for display in field.displays
                    for title in (display.title,)
                )
                continue
            topic = (
                label.text().replace("&", "").strip()
                if isinstance(label, QLabel)
                else _humanize_object_name(field.objectName())
            )
            if not topic:
                continue
            target = _preferred_focus_target(field)
            keywords = [section, topic, path, *(reference.governs for reference in row.references)]
            keywords.extend(former_location(ref.field) for ref in row.references)
            if group_index >= 0:
                keywords.append(SETTINGS_GROUPS[group_index].label)
            keywords.extend(reference.topic for reference in row.references)
            titles = [topic, field.accessibleName()]
            if isinstance(field, QAbstractButton):
                titles.append(field.text())
            descriptions: list[str] = []
            details = [
                details_plain(reference, detail)
                for reference in row.references
                if (detail := reference.details) is not None
            ]
            for widget in (field, *field.findChildren(QWidget)):
                keywords.extend(
                    (
                        _humanize_object_name(widget.objectName()),
                        widget.accessibleName(),
                        widget.toolTip(),
                    )
                )
                if widget.toolTip():
                    descriptions.append(widget.toolTip())
                if isinstance(widget, QLineEdit):
                    keywords.append(widget.placeholderText())
                elif isinstance(widget, QComboBox):
                    keywords.extend(widget.itemText(index) for index in range(widget.count()))
                elif isinstance(widget, QAbstractButton):
                    keywords.append(widget.text())
                terms = _search_terms(widget)
                keywords.extend(terms)
                titles.extend(terms)
            if advanced:
                keywords.append("advanced")
            entries.append(
                _SettingsSearchEntry(
                    section=section,
                    topic=topic,
                    group_index=group_index,
                    advanced=advanced,
                    target=target,
                    searchable_text=" ".join(
                        value.casefold() for value in keywords if value.strip()
                    ),
                    description=next((value for value in descriptions if value), ""),
                    title_text="\n".join(
                        " ".join(value.replace("&", "").casefold().split())
                        for value in titles
                        if value.strip()
                    ),
                    details_text=" ".join(" ".join(details).casefold().split()),
                    snippets=tuple((*descriptions, *details)),
                    path=path,
                )
            )
        for panel in self._overviews:
            spec = panel.spec
            section = group_caption(GROUPS_BY_KEY[spec.group])
            title = spec.title()
            entries.append(
                _SettingsSearchEntry(
                    section,
                    title,
                    GROUP_KEYS.index(spec.group),
                    False,
                    panel,
                    " ".join((section, title, spec.title.text)).casefold(),
                    overview_words.OVERVIEW_SAVED(),
                    title_text=title.casefold(),
                )
            )
        if self._inbox_window is not None:
            from beatneat.ui.inbox_settings import search_rows
            from beatneat.ui.messages_inbox import INBOX_HEADING as INBOX

            for key, name in search_rows().items():
                entries.append(
                    _SettingsSearchEntry(
                        INBOX(),
                        name,
                        GROUP_KEYS.index("inbox"),
                        False,
                        None,
                        f"{INBOX()} {name}".casefold(),
                        "",
                        title_text=name.casefold(),
                        control="inboxRow_" + key,
                    )
                )
        return tuple(entries)

    @staticmethod
    def _deferred_search_entry(
        reference: SettingReference, group_index: int, terms: tuple[str, ...]
    ) -> _SettingsSearchEntry:
        detail = reference.details
        description = reference.governs
        text = details_plain(reference, detail) if detail is not None else ""
        group = GROUPS_BY_KEY[reference.group]
        section = group_caption(group)
        topic = field_caption(reference.field, reference.topic)
        keywords = [
            group.label,
            section,
            topic,
            reference.topic,
            _humanize_object_name(reference.control),
            subgroup_path(reference.field),
            former_location(reference.field),
            description,
            *terms,
        ]
        if detail is not None:
            keywords.extend(option.name for option in detail.options)
        return _SettingsSearchEntry(
            section=section,
            topic=topic,
            group_index=group_index,
            advanced=not reference.placement.essential,
            target=None,
            searchable_text=" ".join(keywords).casefold(),
            description=description,
            title_text="\n".join((topic, reference.topic, *terms)).casefold(),
            details_text=" ".join(text.casefold().split()),
            snippets=(description, text),
            field=reference.field,
            path=subgroup_path(reference.field),
        )

    def _search_changed(self, text: str) -> None:
        self._search_timer.stop()
        if text and self.search_box.isModified():
            # A single letter can match hundreds of rows. Hide old matches
            # immediately and build just the last query in a burst of typing.
            self._pending_search = None
            self.search_results.hide()
            self.search_status.clear()
            self._search_timer.start()
        else:
            self._update_search_results(text)

    def _finish_typing(self) -> None:
        self._search_timer.stop()
        self._update_search_results(self.search_box.text())

    def _update_search_results(self, text: str) -> None:
        self._pending_search = None
        query = " ".join(text.casefold().split())
        self.search_results.clear()
        if not query:
            self.search_status.clear()
            self.search_results.hide()
            return
        terms = query.split()
        matches = [
            (index, entry)
            for index, entry in enumerate(self._search_entries)
            if all(term in entry.searchable_text or term in entry.details_text for term in terms)
        ]

        # Exact labels and explicit search terms (such as "whole albums")
        # still beat incidental phrases inside a longer name.
        def name_rank(entry: _SettingsSearchEntry) -> tuple[int, bool, int]:
            name = " ".join(entry.topic.casefold().split())
            if name == query:
                return 0, False, 0
            if name.startswith(query):
                # The main setting precedes its advanced options, such as batch size.
                return 1, entry.advanced, len(name)
            if query in entry.title_text.splitlines():
                return 2, False, 0
            return (3 if query in name else 4), False, 0

        def phrase(entry: _SettingsSearchEntry) -> bool:
            return query in entry.searchable_text or query in entry.details_text

        matches.sort(
            key=lambda item: (
                name_rank(item[1]),
                query not in item[1].title_text,
                not phrase(item[1]),
                not all(term in item[1].searchable_text for term in terms),
                not item[1].section.casefold().startswith(query),
                item[1].advanced,
                item[1].section.casefold(),
                item[1].topic.casefold(),
            )
        )
        for index, entry in matches:
            where = f"{entry.section} · Advanced" if entry.advanced else entry.section
            item = QListWidgetItem(f"{where}  →  {entry.topic}")
            item.setData(Qt.ItemDataRole.UserRole, index)
            # 0.8.60: the line shown names the row's section and sub-group too.
            path = entry.path or entry.section
            line = (
                f"{entry.topic}  →  {path} · Advanced"
                if entry.advanced
                else (f"{entry.topic}  →  {path}")
            )
            item.setData(LINE_ROLE, line)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, line)
            description = entry.description or f"Open {entry.section} settings"
            snippet = matching_sentence(query, entry.snippets)
            if snippet:
                item.setData(SNIPPET_ROLE, snippet)
                description = snippet
            if not all(term in entry.searchable_text for term in terms):
                description = f"Found in the setting's details. {description}"
            item.setToolTip(description)
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, item.toolTip())
            self.search_results.addItem(item)
        count = len(matches)
        # Count only the names people actually see, not aliases or explanations.
        named = sum(query in " ".join(entry.topic.casefold().split()) for _, entry in matches)
        if not count:
            status = "No matches"
        else:
            status = words.SETTINGS_NAMED(
                n=named, mentions=words.SETTINGS_MENTIONS(n=count - named)
            )
        self.search_status.setText(status)
        self.search_results.setVisible(bool(matches))
        if matches:
            self.search_results.setCurrentRow(0)

    def _open_current_search_result(self) -> None:
        if self._search_timer.isActive():
            self._finish_typing()
        current = self.search_results.currentItem()
        if current is not None:
            self._open_search_result(current)

    def _open_search_result(self, item: QListWidgetItem) -> None:
        entry_index = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry_index, int) or not 0 <= entry_index < len(self._search_entries):
            return
        self._navigate_to_result(self._search_entries[entry_index])

    def open_shortcut(self, field: str) -> None:
        """Use search's incremental build and cancellation for a still-deferred editor."""
        entry = next((entry for entry in self._search_entries if entry.field == field), None)
        if entry is not None:
            self._navigate_to_result(entry)
        else:
            self._pending_search = None
            self._open_from_tile(field)

    def _navigate_to_result(self, entry: _SettingsSearchEntry) -> None:
        self._pending_search = None
        index = entry.group_index
        if self.isVisible() and index >= 0 and not self._groups[index].attached:
            # Use the category's normal incremental build. Do not retain a list item
            # that a second query can delete, or steal focus after leaving Settings.
            self.search_results.hide()
            self.search_status.clear()
            self._pending_search = entry
            self.group_index.setCurrentRow(index)
            self._group_shown(index)
            # The overviews at the top of a category are ready before its editors.
            # Render the requested one now, away from the final form layout.
            if isinstance(entry.target, OverviewPanel) and entry.target.isVisible():
                self._pending_search = None
                self._focus_search_result(entry)
            return
        self._focus_search_result(entry)

    def _focus_search_result(self, entry: _SettingsSearchEntry) -> None:
        target = entry.target
        if isinstance(target, OverviewPanel):
            target.toggle.setChecked(True)
            target = target.toggle
        elif entry.field:
            target = self.open_field(entry.field)
        elif entry.control.startswith("inboxRow_"):
            self.open_group("inbox")
            if self.inbox_panel is not None:
                self.inbox_panel.tabs.setCurrentIndex(0)
                target = self.inbox_panel.rows.get(entry.control.removeprefix("inboxRow_"))
                if target is None:
                    target = self.inbox_panel.add
        elif entry.control:
            target = self.find_control(entry.control)
        if target is None:
            return
        # Opening the group again would synchronously build every remaining editor.
        if not isinstance(entry.target, OverviewPanel) or not target.isVisible():
            self._open_widget(target)
        self.search_results.hide()
        self.search_status.setText(f"Opened {entry.section} → {entry.topic}")
        _scroll_into_view(target)
        target.setFocus(Qt.FocusReason.ShortcutFocusReason)
        # 0.8.60: the row is tinted for a moment, so the eye finds it.
        self.flash_row(target)

    # -- opening a setting ----------------------------------------------------------------------

    def find_control(self, control_name: str, *, build: bool = True) -> QWidget | None:
        """The control named ``control_name`` in the workspace (a group or the header)."""

        if not control_name:
            return None
        index = self._deferred_group_by_control.get(control_name)
        if build and index is not None:
            self.attach_group(index)
        if control_name == "backupUsageStatus":
            return self.findChild(QWidget, "recoverySpace")
        return self.findChild(QWidget, control_name)

    def open_setting(self, tab_key: str, control_name: str = "") -> QWidget | None:
        """Open the group that holds one named control and focus it.

        ``tab_key`` is a group key or a former tab's key (documentation links name those);
        without a control the group (or the former tab's main group) opens. Unknown keys are
        ignored rather than opening an unrelated group.
        """

        if tab_key not in SETTINGS_TAB_KEYS and tab_key not in GROUP_KEYS:
            return None
        self.search_box.clear()
        self.search_results.hide()
        target = self.find_control(control_name)
        if target is None or (
            self._group_of(target) < 0
            and not self._switch_row.isAncestorOf(target)
            and not self.profile_card.isAncestorOf(target)
        ):
            group = tab_key if tab_key in GROUP_KEYS else _LEGACY_TAB_GROUPS[tab_key]
            page = self.open_group(group)
            self.group_chooser().setFocus(Qt.FocusReason.OtherFocusReason)
            self.search_status.setText(f"Opened {group_caption(GROUPS_BY_KEY[group])}")
            return page
        self._open_widget(target)
        focus = _preferred_focus_target(target)
        if self.inbox_panel is not None:
            for key, original in self.inbox_panel.controls.items():
                if target is original:
                    self.inbox_panel.tabs.setCurrentIndex(0)
                    row = (
                        "playlist_programs"
                        if key == "intake_playlist_folder"
                        else key.removeprefix("intake_")
                    )
                    visible = self.inbox_panel.rows.get(row, self.inbox_panel.add)
                    _scroll_into_view(visible)
                    visible.setFocus(Qt.FocusReason.OtherFocusReason)
                    return cast(QWidget, target)
        _scroll_into_view(focus)
        focus.setFocus(Qt.FocusReason.OtherFocusReason)
        topic = next(
            (
                entry.topic
                for entry in self._search_entries
                if entry.target in {focus, target} or entry.control == control_name
            ),
            # A row that was not built when the search was made up has no entry for its control.
            next(
                (
                    field_caption(item.field, item.topic)
                    for item in SETTINGS_REFERENCE
                    if item.control == control_name
                ),
                "",
            )
            or (target.accessibleName() if control_name.endswith("Panel") else "")
            or _humanize_object_name(control_name),
        )
        index = self._group_of(target)
        where = group_caption(self._groups[index].group) if index >= 0 else "Settings"
        self.search_status.setText(f"Opened {where} → {topic}")
        return focus

    def open_field(self, field: str) -> QWidget | None:
        """Open the group that holds setting ``field`` and focus its control."""

        reference = next((item for item in SETTINGS_REFERENCE if item.field == field), None)
        if reference is None:
            return None
        return self.open_setting(reference.group, reference.control)

    def reveal(self, widget: QWidget) -> bool:
        """Open the group that holds ``widget`` (unfolding Advanced), scroll it into view and
        focus it (0.7.74). A refused save opens the first setting it names this way. False: not
        in a group."""

        if self._open_widget(widget) < 0:
            if self._switch_row.isAncestorOf(widget) or self.profile_card.isAncestorOf(widget):
                _preferred_focus_target(widget).setFocus(Qt.FocusReason.OtherFocusReason)
                return True
            return False
        self.search_results.hide()
        focus = _preferred_focus_target(widget)
        _scroll_into_view(focus)
        focus.setFocus(Qt.FocusReason.OtherFocusReason)
        return True

    # -- informationals -----------------------------------------------------------------------

    def show_setting_details(self, button: SettingInfoButton) -> None:
        """Select a setting and put its existing editor beside its explanation."""

        field = button.references[0].field
        entry = self._form_editors.get(field)
        if entry is None or not self.isVisible():
            self._show_setting_help(button)
            return
        if self._inspector is None:
            self._inspector = SettingInspector(self, self._show_setting_help)
            self._inspector.close_requested.connect(self._close_inspector)
            self._inspector.reset_requested.connect(self._reset_row)
            self._inspector.open_related.connect(self._inspect_related_setting)
        inspector = self._inspector
        if inspector.origin is not button:
            self._close_inspector(return_focus=False)
            self._open_widget(button)
            if not inspector.show_for(button, *entry):
                self._show_setting_help(button)
                return
            if field == "naming_template":
                example = self.find_control("namingPatternPreview")
                editor = self.find_control("namingTemplateEdit")
                if isinstance(example, QLabel) and isinstance(editor, QLineEdit):
                    inspector.set_live_preview(example, editor)
        inspector.reset_button.setEnabled(not self._read_only)
        inspector.show_problem(self._invalid_field, self._value_problem)
        self._layout_inspector()
        editor = inspector.editor
        target = _preferred_focus_target(editor) if editor is not None else inspector.text
        (target if target.isEnabled() else inspector.text).setFocus(Qt.FocusReason.OtherFocusReason)

    def _layout_inspector(self) -> None:
        panel = self._inspector
        if panel is None or panel.origin is None:
            return
        if self.width() >= _INSPECTOR_SIDE_WIDTH:
            panel.setFixedWidth(_INSPECTOR_WIDTH)
            if self._body.indexOf(panel) < 0:
                self._body.addWidget(panel)
        else:
            if self._body.indexOf(panel) >= 0:
                self._body.removeWidget(panel)
            width = min(_INSPECTOR_WIDTH, self.group_stack.width())
            position = self.group_stack.mapTo(self, QPoint(self.group_stack.width() - width, 0))
            panel.setFixedWidth(width)
            panel.setGeometry(position.x(), position.y(), width, self.group_stack.height())
            panel.raise_()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            watched is self.search_box
            and isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
        ):
            if event.key() == Qt.Key.Key_Escape and (
                self._search_timer.isActive() or self.search_results.isVisible()
            ):
                self._search_timer.stop()
                self._pending_search = None
                self.search_results.hide()
                self.search_results.clear()
                self.search_status.clear()
                return True
            if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.search_box.text():
                if self._search_timer.isActive() or self.search_results.isHidden():
                    self._finish_typing()
                elif self.search_results.count():
                    step = 1 if event.key() == Qt.Key.Key_Down else -1
                    self.search_results.setCurrentRow(
                        (self.search_results.currentRow() + step) % self.search_results.count()
                    )
                return True
        if watched is self.group_stack and event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            # Moving between the side and overlay layouts changes the stack's geometry too.
            # Wait for its current layout pass to finish before moving the inspector again.
            self._inspector_layout_timer.start(0)
        if watched is self.group_index and event.type() in (
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
        ):
            # A parent's style event can arrive before the list's font has been polished.
            self._side_column_fit.start()
        return super().eventFilter(watched, event)

    def hideEvent(self, event: QHideEvent) -> None:
        self._pending_search = None
        self._group_build_timer.stop()
        self._close_inspector(return_focus=False)
        super().hideEvent(event)

    def _close_inspector(self, *, return_focus: bool = True) -> None:
        panel = self._inspector
        if panel is None or panel.origin is None:
            return
        origin = panel.origin
        panel.release()
        self._body.removeWidget(panel)
        if return_focus and origin.isVisible():
            origin.setFocus(Qt.FocusReason.OtherFocusReason)

    def _inspect_related_setting(self, field: str) -> None:
        self._close_inspector(return_focus=False)
        if self.open_field(field) is not None:
            self.install_info_buttons(SETTINGS_BY_FIELD[field].group)
            button = next(
                (
                    item
                    for item in self.setting_info_buttons
                    if SETTINGS_BY_FIELD[field] in item.references
                ),
                None,
            )
            control = self.find_control(SETTINGS_BY_FIELD[field].control)
            if button is not None:
                self.show_setting_details(button)
            elif self._callbacks.show_setting_help is not None and control is not None:
                # 0.8.61: a row without a button: Help explains it, as F1 on its control does.
                self._callbacks.show_setting_help((SETTINGS_BY_FIELD[field],), control)

    def _show_setting_help(self, button: SettingInfoButton) -> None:
        """Open the same setting's help without moving its editor."""

        if self._callbacks.show_setting_details is not None:
            self._callbacks.show_setting_details(button)
            return
        if self._details_dialog is None:
            self._details_dialog = SettingDetailsDialog(self, self._open_documentation)
        self._details_dialog.show_for(button)

    @property
    def setting_details_dialog(self) -> SettingDetailsDialog | None:
        """The details window, once an info button opened it."""

        return self._details_dialog

    def _open_documentation(self, section_id: str) -> None:
        self._callbacks.show_documentation(section_id)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(
            self, "_side_column"
        ):
            self._side_column_fit.start()
            self._refresh_category_icons()
            # 0.8.35 (part QA): a theme gives every widget the same sizes (one template), so only
            # a new font (the Text size) measures the groups again (35-180 ms on first show).
            if event.type() == QEvent.Type.FontChange:
                if not self._narrow:
                    self._wide_need = None  # measured again at the next resize
                if self.isVisible():
                    self._width_timer.start()

    def sizeHint(self) -> QSize:
        return QSize(960, 720)


def _setting_name(field: str) -> str:
    """A setting's name as Settings shows it."""

    reference = SETTINGS_BY_FIELD.get(field)
    return reference.topic if reference is not None else _humanize_object_name(field)


def _loose_subgroup(group: str, section: str) -> SettingsSubgroup:
    """The sub-group of a row the table does not list yet (the layout test fails until it is)."""

    return SettingsSubgroup(
        "more", group, section, "More settings", "Not sorted into a sub-group yet.", "list", 1, ()
    )


def _hoist_choices(
    runs: Sequence[tuple[SubgroupHeading, Sequence[tuple[SourceRow, QWidget]]]],
) -> None:
    """Rows of one sub-group with the same few choices (the field write policies) show those
    choices once, in the sub-group's heading, instead of under each row."""

    for heading, members in runs:
        shared: dict[tuple[tuple[str, str], ...], list[QComboBox]] = {}
        options_of: dict[tuple[tuple[str, str], ...], list[tuple[SettingOption, ...]]] = {}
        for row, field in members:
            if len(row.references) != 1:
                continue
            reference = row.references[0]
            details = reference.details
            if details is None or not 2 <= len(details.options) <= CHOICE_BULLETS_MAX:
                continue
            if not all(option.value for option in details.options):
                continue
            control = (
                field
                if field.objectName() == reference.control
                else field.findChild(QWidget, reference.control)
            )
            if not isinstance(control, QComboBox):
                continue
            key = tuple((option.name, option.value) for option in details.options)
            shared.setdefault(key, []).append(control)
            options_of.setdefault(key, []).append(details.options)
        for key, controls in shared.items():
            if len(controls) < 2:
                continue
            heading.set_legend(shared_choice_lines(options_of[key]))
            for control in controls:
                control.setProperty(CHOICES_IN_HEADING_PROPERTY, True)
            break


# A former tab's key → the group most of its rows went to (documentation links name tabs).
_LEGACY_TAB_GROUPS: dict[str, str] = {
    "library": "library",
    "fingerprinting": "identification",
    "providers": "identification",
    "naming": "albums",
    "artwork": "covers",
    "integrations": "plex",
    "safety": "safety",
    "appearance_diagnostics": "appearance",
}


def _box_layouts(root: QWidget) -> Iterator[QBoxLayout]:
    """Every box layout under ``root`` (its widgets' layouts and the layouts inside them),
    innermost first; a form's own rows are not box layouts."""

    def walk(layout: QLayout) -> Iterator[QBoxLayout]:
        for inner in nested_layouts(layout):
            yield from walk(inner)
        if isinstance(layout, QBoxLayout):
            yield layout

    for widget in root.findChildren(QWidget):
        layout = widget.layout()
        if layout is not None and not isinstance(widget, (QComboBox, QAbstractButton)):
            yield from walk(layout)


def _set_fold(button: QToolButton, body: QWidget, expanded: bool) -> None:
    button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
    layout = body.layout()
    if expanded and layout is not None:
        # 0.8.58: its rows changed while folded (a hidden row does not tell its form): measured
        # again, so no description keeps a height from before.
        layout.invalidate()
    body.setVisible(expanded)


def _control_names(form_widget: QWidget) -> list[str]:
    return [
        widget.objectName() for widget in form_widget.findChildren(QWidget) if widget.objectName()
    ]


def _mark_transparent(widget: QWidget) -> None:
    widget.setProperty("settingsTransparent", True)


def _let_shrink(combo: QComboBox) -> None:
    """A choice box as wide as its longest choice when there is room, narrower when there is
    not (``COMBO_SHRINK_CHARACTERS``); its list opens as wide as its choices either way."""

    narrowest = combo.fontMetrics().averageCharWidth() * COMBO_SHRINK_CHARACTERS + 40
    if combo.minimumWidth() == 0 and combo.minimumSizeHint().width() > narrowest:
        combo.setMinimumWidth(narrowest)


def _section_form(object_name: str) -> tuple[QWidget, QFormLayout]:
    widget = QWidget()
    widget.setObjectName(object_name)
    _mark_transparent(widget)
    form = QFormLayout(widget)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setContentsMargins(0, 4, 0, 10)
    form.setSpacing(10)
    return widget, form


def _scroll_into_view(widget: QWidget) -> None:
    """Scroll the Settings scroll area that holds ``widget`` until it is visible, and keep it so
    while the page's layout settles."""

    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QScrollArea):
            for earlier in parent.findChildren(
                _InViewUntilSettled, options=Qt.FindChildOption.FindDirectChildrenOnly
            ):
                earlier.stop()
            _InViewUntilSettled(parent, widget)
            return
        parent = parent.parentWidget()


class _InViewUntilSettled(QObject):
    """Keeps a widget in view of its scroll area for a moment after it was scrolled to (0.8.63).

    A row's text can wrap onto another line once the page has its final width, an event-loop turn
    after the scroll. The page then grows above the widget, which leaves the view: the setting a
    refused save named could not be seen. A scroll of the person's own ends it at once.
    """

    _SETTLE_MS: ClassVar[int] = 500

    def __init__(self, area: QScrollArea, widget: QWidget) -> None:
        super().__init__(area)
        self._area, self._widget = area, widget
        self._stopped = False
        self._bar = area.verticalScrollBar()
        self._ensure()
        self._bar.rangeChanged.connect(self._page_resized)
        QTimer.singleShot(self._SETTLE_MS, self, self.stop)

    def _page_resized(self, _minimum: int, _maximum: int) -> None:
        if self._stopped:
            return
        if self._bar.value() != self._value:
            self.stop()  # scrolled by hand (or by another jump) since
            return
        self._ensure()

    def _ensure(self) -> None:
        if not shiboken6.isValid(self._widget):
            self.stop()
            return
        self._area.ensureWidgetVisible(self._widget, 24, 48)
        self._value = self._bar.value()

    def stop(self) -> None:
        if not self._stopped:
            self._stopped = True
            self.deleteLater()


def _preferred_focus_target(field: QWidget) -> QWidget:
    credential_button = field.property("settingsCredentialChangeButton")
    parent = field.parentWidget()
    if isinstance(credential_button, str) and parent is not None:
        button = parent.findChild(QPushButton, credential_button)
        if button is not None:
            return button
    for widget in (field, *field.findChildren(QWidget)):
        if widget.focusPolicy() != Qt.FocusPolicy.NoFocus and widget.isEnabled():
            return widget
    return field


def _humanize_object_name(value: str) -> str:
    # A spanning row has no separate form label. Keep search and direct links in sync.
    tag_editor = SETTINGS_BY_FIELD["tag_editor_enabled"]
    if value == tag_editor.control:
        return tag_editor.topic
    if value == "requiredSafetyPolicies":
        return messages_write_safety.WRITES_HEADING()
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value)
    words = re.sub(
        r"\b(?:check box|combo box|line edit|spin box|button|setting|status|edit)\b",
        " ",
        words,
        flags=re.IGNORECASE,
    )
    return " ".join(words.split())


# 0.7.74: a setting a refused save names is marked (the theme draws QLineEdit[invalid="true"]
# and its kin with the danger colour; the accessible description says "Invalid: ..."), so
# "check highlighted values" names something that is highlighted.
INVALID_PROPERTY = "invalid"
_BASE_DESCRIPTION_PROPERTY = "invalidBaseDescription"
_CLEAR_CONNECTED_PROPERTY = "invalidClearsOnEdit"


def mark_invalid(widget: QWidget, message: str) -> None:
    """Highlight one setting's editor as refused, with the reason, until it is edited."""

    if not widget.property(INVALID_PROPERTY):
        widget.setProperty(_BASE_DESCRIPTION_PROPERTY, widget.accessibleDescription())
    widget.setProperty(INVALID_PROPERTY, True)
    widget.setAccessibleDescription(f"Invalid: {message}")
    if isinstance(widget, QLineEdit) and not widget.property(_CLEAR_CONNECTED_PROPERTY):
        widget.setProperty(_CLEAR_CONNECTED_PROPERTY, True)
        widget.textEdited.connect(lambda _text, edited=widget: clear_invalid(edited))
    _repolish(widget)


def clear_invalid(widget: QWidget) -> None:
    """Remove a refused save's highlight (a later save or an edit of the value)."""

    if not widget.property(INVALID_PROPERTY):
        return
    widget.setProperty(INVALID_PROPERTY, False)
    base = widget.property(_BASE_DESCRIPTION_PROPERTY)
    widget.setAccessibleDescription(base if isinstance(base, str) else "")
    _repolish(widget)


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def settings_form(object_name: str) -> tuple[QWidget, QFormLayout]:
    """Create the standard Settings form surface (the workspace moves its rows into groups)."""

    tab = QWidget()
    tab.setObjectName(object_name)
    form = QFormLayout(tab)
    form.setContentsMargins(14, 14, 14, 14)
    form.setSpacing(10)
    return tab, form


def read_only_status(text: str, object_name: str, *, tone: str = "idle") -> QLabel:
    """Render factual capability or mandatory policy copy unlike an editable control."""

    label = QLabel(text)
    label.setObjectName(object_name)
    label.setProperty("readOnlyStatus", True)
    label.setProperty("tone", tone)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label
