"""The Help side panel (0.8.4), answer first since 0.8.59.

The panel opens beside the current workspace and pushes it aside, so reading help never covers
what it explains. It shows one page at a time, in one column (it works in the narrowest window,
1,080 pixels, and at the Large text size):

* a topic (``ui/help_topics``): a header with its tile, its place in the app and its title; the
  answer in one sentence and three things to know (``ui/help_cards.TOPIC_CARDS``); then the
  page's keys, its "Do next" and "Understand" cards, the settings that govern it with their
  values now, the words it uses, and a "Still unsure?" row offering the Assistant or the tour;
* a setting: its answer, its value Now, its Default and its starting Profile's value with "Go to
  this setting", each choice and its effect (the value now marked), when to change it, what
  never changes, the settings it works with, and folds for what it decides, its default, its
  example and its names for scripts;
* the settings that govern a topic, each with its value now;
* the state badges (``design_system.LegendView``).

The header and the answer are built at once; the rest of a page right after the first frame
(``ensure_built`` finishes it at once). A page asked for while Help is hidden is built when Help
shows, so building the window builds no page.

The search above the page (0.8.59, from option B) groups its results under All, Topics, Settings
and Keys, with the matched words marked; chips limit it to the page you are on or to the
focused control; Up and Down move through the results and Enter opens one. It runs off the GUI
thread (``help_topics.search_help_groups``), so typing never waits for the index.

Help's left edge (0.8.59, from option C) drags it from 360 to 560 pixels wide; a narrow window
gives the workspace room first. The width is remembered on this computer as interface state (the
window's ``GuidanceController`` saves it off the GUI thread), not a setting.

"Open the full guide" (Ctrl+F1, 0.8.58) stays in view under every page, the search included, and
opens the full guide at the matching place. Escape closes the panel and returns the focus to
where it was. Nothing in Help is recorded or sent. Every colour comes from the theme
(``ui/guidance_theme``).
"""

from __future__ import annotations

from collections.abc import Callable
from contextvars import copy_context
from dataclasses import dataclass, field
from functools import partial
from typing import Literal

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QHideEvent,
    QKeyEvent,
    QKeySequence,
    QResizeEvent,
    QShortcut,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.db.ui_state_repository import HELP_PANEL_MAX_WIDTH, HELP_PANEL_MIN_WIDTH
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import _theme_tokens, add_line_edit_icon, set_action_icon
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.design_system import LegendView
from beatneat.ui.documentation_business_logic import SettingReference
from beatneat.ui.documentation_model import setting_anchor
from beatneat.ui.documentation_related import related_words
from beatneat.ui.help_cards import (
    choice_parts,
    current_value,
    default_settings,
    is_current_choice,
    plain_prose,
    portability_words,
    setting_answer,
    setting_values,
    topic_card,
    value_words,
    works_with,
)
from beatneat.ui.help_topics import (
    EVERYWHERE_KEYS,
    FULL_GUIDE_KEY,
    HELP_TOPIC_ID,
    STATE_BADGES_TOPIC_ID,
    HelpScope,
    HelpSearchGroups,
    HelpSearchResult,
    HelpTopic,
    KeyHintSpec,
    help_topic,
    is_workspace_topic,
    page_scope,
    search_help_groups,
    setting_for_link,
    setting_scope,
    topic_place,
    warm_search_index,
)
from beatneat.ui.help_widgets import (
    ChoiceCard,
    ElidedLabel,
    HelpCard,
    HelpEdge,
    HelpFold,
    HelpValueRow,
    ResultRow,
    label,
    tile,
)
from beatneat.ui.layout_items import layout_widgets
from beatneat.ui.related_settings import RelatedSetting
from beatneat.ui.related_settings_widgets import RelatedSettings
from beatneat.ui.review_keys import REVIEW_KEYS, ReviewKey
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.setting_details.render import choices_summary, location
from beatneat.ui.setting_info import SettingScriptNameButton
from beatneat.ui.wrapping_row import WrappingRowLayout

# The default width; the drag edge keeps Help between the two bounds (0.8.59).
PANEL_WIDTH = 400
MIN_WIDTH = HELP_PANEL_MIN_WIDTH
MAX_WIDTH = HELP_PANEL_MAX_WIDTH
# The room the rail and the workspace keep beside Help: the narrowest window (1,080 pixels,
# the window's minimum) leaves Help 360.
WORKSPACE_ROOM = 720
# A page lists this many of its keys; a taller panel lists every key at once.
KEYS_SHOWN = 6
TALL_PANEL = 900
# The search's All view shows this many rows of each group; a group's own view up to the second.
ALL_GROUP_ROWS = 3
GROUP_ROWS = 50
SEARCH_DELAY_MS = 90
# The separator of the header's place: Settings, its group, its section.
_CRUMB = "›"  # noqa: RUF001
_SETUP_LINK_TOPICS = frozenset({HELP_TOPIC_ID, "overview", "library", "settings"})

PageKind = Literal["topic", "setting", "settings"]
SearchFilter = Literal["all", "topics", "settings", "keys"]
_FILTERS: tuple[tuple[SearchFilter, str], ...] = (
    ("all", "All"),
    ("topics", "Topics"),
    ("settings", "Settings"),
    ("keys", "Keys"),
)


@dataclass(frozen=True, slots=True)
class _Page:
    kind: PageKind
    topic_id: str = ""
    references: tuple[SettingReference, ...] = field(default=())
    # A setting page's name: the Settings row's (a row can hold two settings).
    setting_topic: str = ""

    @property
    def title(self) -> str:
        if self.kind == "setting":
            return f"About {self.setting_topic or _setting_topic(self.references)}"
        topic = help_topic(self.topic_id)
        if self.kind == "settings":
            return f"Settings that govern {topic.title}"
        return topic.title


def _setting_topic(references: tuple[SettingReference, ...]) -> str:
    return references[0].topic if references else ""


def full_guide_target(topic_id: str, references: tuple[SettingReference, ...] = ()) -> str:
    """Where the full guide opens for a page (0.8.58): a setting's own entry in Settings in
    detail, else the topic's section (Help's own topics: the guide's start, the overview)."""

    if references:
        return setting_anchor(references[0].group, references[0].field)
    return help_topic(topic_id).section_id


class KeyHint(QWidget):
    """A keyboard shortcut as key caps beside the action it triggers.

    A cap keeps the design system's compact key size (mono 600, radius 4, the line-strong
    border; ``QLabel#keyCap``) in any row: it is centred, never stretched to the row's height
    beside a taller button (0.8.26).
    """

    def __init__(self, spec: KeyHintSpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setObjectName("keyHint")
        self.setAccessibleName(f"{spec.text}: {spec.action}")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.caps: list[QLabel] = []
        centred = Qt.AlignmentFlag.AlignVCenter
        for index, key in enumerate(spec.keys):
            if index:
                join = QLabel("+")
                join.setObjectName("keyHintJoin")
                layout.addWidget(join, 0, centred)
            cap = QLabel(key)
            cap.setObjectName("keyCap")
            cap.setTextFormat(Qt.TextFormat.PlainText)
            cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cap.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            layout.addWidget(cap, 0, centred)
            self.caps.append(cap)
        layout.addStretch(1)


def _key_grid(specs: tuple[KeyHintSpec | ReviewKey, ...]) -> QWidget:
    grid_widget = QWidget()
    grid_widget.setObjectName("helpKeyHints")
    column = QVBoxLayout(grid_widget)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(8)
    previous_group = ""
    for item in specs:
        if isinstance(item, ReviewKey):
            group_id = item.group_message.context
            spec = KeyHintSpec(item.keys, item.action_message(), item.group_message())
        else:
            spec = item
            group_id = spec.group
        if group_id and group_id != previous_group:
            # Group by the identifier even when two translations happen to be identical.
            previous_group = group_id
            group = spec.group
            heading = QLabel(group)
            heading.setObjectName("helpKeyGroup")
            heading.setWordWrap(True)
            heading.setAccessibleName(f"Keys to {group[0].lower()}{group[1:]}")
            column.addWidget(heading)
        # A long combination only takes space from its own description.
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(KeyHint(spec))
        action = QLabel(spec.action)
        action.setObjectName("keyHintAction")
        action.setWordWrap(True)
        row.addWidget(action, 1)
        column.addLayout(row)
    return grid_widget


class HelpLink(QPushButton):
    """A quiet text link inside Help."""

    def __init__(self, text: str, object_name: str, tool_tip: str) -> None:
        # Qt reads a single "&" as a mnemonic and hides it ("Safety & recovery").
        super().__init__(text.replace("&", "&&"))
        self.setObjectName(object_name)
        self.setProperty("kind", "quiet")
        # Documentation links keep their text only (decorate_action_buttons skips them).
        self.setProperty("documentationLink", True)
        self.setToolTip(tool_tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)


def _icon_button(key: str, object_name: str, name: str, tip: str) -> QPushButton:
    button = QPushButton()
    button.setObjectName(object_name)
    button.setProperty("helpIconButton", True)
    button.setProperty("documentationLink", True)
    button.setAccessibleName(name)
    button.setToolTip(tip)
    button.setFixedSize(28, 28)
    button.setAutoDefault(False)
    set_action_icon(button, key, size=16)
    return button


def _wrap_row(widgets: list[QWidget], spacing: int = 8) -> QWidget:
    row = QWidget()
    row.setObjectName("helpWrapRow")
    layout = WrappingRowLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for widget in widgets:
        layout.addWidget(widget)
    return row


class HelpPanel(QFrame):
    """Help beside the workspace: search, the answer for what you look at, keys and links."""

    closed = Signal()
    tour_requested = Signal()
    setup_requested = Signal()
    # A full-guide section id or anchor (``DocumentationWorkspace.open_section``).
    full_guide_requested = Signal(str)
    # (Settings tab key, control objectName): open that setting in Settings.
    setting_requested = Signal(str, str)
    # 0.8.59: "Ask the Assistant" with what Help shows (a topic's or a setting's name).
    assistant_requested = Signal(str)
    # 0.8.59: the width to remember, once the edge is let go.
    width_changed = Signal(int)
    # 0.8.59: the panel shows (the window reads the remembered width on the first).
    shown = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        current_settings: Callable[[], UserSettings] | None = None,
        assistant_available: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("helpPanel")
        self.setAccessibleName(words.HELP_NAME())
        self._current_settings = current_settings or default_settings
        self._assistant_available = assistant_available or (lambda: False)
        self._preferred_width = PANEL_WIDTH
        self._watched_window: QWidget | None = None
        self._width_timer = deferred_layout_timer(self, self._apply_width)
        self._show_timer = deferred_layout_timer(self, self._prepare_visible)
        self.setFixedWidth(PANEL_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 12)
        layout.setSpacing(10)

        layout.addWidget(self._build_header())

        self.search_box = QLineEdit()
        self.search_box.setObjectName("helpSearchEdit")
        self.search_box.setAccessibleName(words.HELP_SEARCH())
        self.search_box.setPlaceholderText(words.HELP_HINT())
        enable_search_clear(self.search_box)
        self.search_box.setToolTip(
            "Search every Help topic, setting and key by its words. Up and Down move through "
            "the results; Enter opens one."
        )
        add_line_edit_icon(self.search_box, "search")
        self.search_box.textChanged.connect(self._search_text_changed)
        self.search_box.returnPressed.connect(self._open_current_result)
        self.search_box.installEventFilter(self)
        layout.addWidget(self.search_box)

        self.search_view = self._build_search_view()
        self.search_view.hide()
        layout.addWidget(self.search_view, 1)

        self.page_scroll = QScrollArea()
        self.page_scroll.setObjectName("helpScroll")
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.page_scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.content = QWidget()
        self.content.setObjectName("helpContent")
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 6, 4)
        self.content_layout.setSpacing(14)
        self.page_scroll.setWidget(self.content)
        layout.addWidget(self.page_scroll, 1)

        layout.addWidget(self._build_footer())

        # 0.8.59 (option C): the edge that widens Help, over its left border.
        self.edge = HelpEdge(self, lambda: self.width(), PANEL_WIDTH)
        self.edge.width_requested.connect(self._drag_width)
        self.edge.width_committed.connect(self._commit_width)

        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._escape.activated.connect(self.close_panel)
        # Alt+Left and Alt+Right are the window's (shell_wiring._walk_history): with the focus in
        # Help they walk Help's history; a second shortcut here would make both ambiguous.

        self._page = _Page("topic", "overview")
        self._history: list[_Page] = []
        self._forward: list[_Page] = []
        # A page opened for what the user looks at follows the workspace; one the user chose
        # (a link, a search result) stays.
        self._contextual = True
        self._return_focus: QWidget | None = None
        # The workspace's topic and what the focused control opens (the search's chips).
        self._context_topic = "overview"
        self._focus_page: _Page | None = None
        self._about: QDialog | None = None
        # Building: a page asked for while hidden waits for the panel to show.
        self._dirty = True
        self._generation = 0
        self._rest: list[Callable[[], None]] = []
        self._tail: QWidget | None = None
        # The values now a page shows (a save that changes one builds it again), and whether
        # it was built tall enough to list every key.
        self._shown_values: dict[str, object] = {}
        self._rendered_tall = False
        self._warmed = False
        # Searching.
        self._filter: SearchFilter = "all"
        self._scope_kind: Literal["", "page", "focus"] = ""
        self._groups: HelpSearchGroups | None = None
        self._rows: list[ResultRow] = []
        self._row_results: list[HelpSearchResult] = []
        self._current_row = -1
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DELAY_MS)
        self._search_timer.timeout.connect(self._start_search)
        self._search_runner = TaskRunner(self)
        self._search_runner.succeeded.connect(self._search_finished)
        self._search_runner.failed.connect(self._search_failed)
        self._searched = ""
        self._warm_runner = TaskRunner(self)
        self._restyle = QTimer(self)
        self._restyle.setSingleShot(True)
        self._restyle.setInterval(0)
        self._restyle.timeout.connect(self._restyled)
        self._sync_full_guide()
        self.hide()

    # -- building the frame ---------------------------------------------------------------------

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("helpHeader")
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.back_button = _icon_button("back", "helpBackButton", "Back", "Back (Alt+Left)")
        self.back_button.clicked.connect(self.go_back)
        self.forward_button = _icon_button(
            "forward", "helpForwardButton", "Forward", "Forward (Alt+Right)"
        )
        self.forward_button.clicked.connect(self.go_forward)
        row.addWidget(self.back_button)
        row.addWidget(self.forward_button)
        self.crumb_place = QLabel()
        self.crumb_place.setObjectName("helpCrumbPlace")
        self.crumb_place.setTextFormat(Qt.TextFormat.PlainText)
        row.addSpacing(4)
        row.addWidget(self.crumb_place)
        self.crumb_rest = ElidedLabel("", "helpCrumbRest")
        row.addWidget(self.crumb_rest, 1)
        self.more_button = QToolButton()
        self.more_button.setObjectName("helpMoreButton")
        self.more_button.setText(words.HELP_MORE())
        self.more_button.setAccessibleName("More Help")
        self.more_button.setToolTip("The tour, the setup, the state badges and About.")
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        menu = QMenu(self.more_button)
        menu.setObjectName("helpMoreMenu")
        self.tour_action = self._menu_action(menu, "Take the tour again", "helpTourAction")
        self.tour_action.triggered.connect(self.tour_requested)
        self.setup_action = self._menu_action(menu, words.SETUP_TITLE(), "helpSetupAction")
        self.setup_action.triggered.connect(self.setup_requested)
        self.legend_action = self._menu_action(
            menu, "What each state badge means", "helpLegendAction"
        )
        self.legend_action.triggered.connect(lambda: self.show_topic(STATE_BADGES_TOPIC_ID))
        menu.addSeparator()
        # 0.8.x (unreleased; part Y8): the version and the license (GPL-3.0-or-later).
        self.about_action = self._menu_action(
            menu, words.SETTINGS_ACTION_ABOUT(), "helpAboutAction"
        )
        self.about_action.triggered.connect(self.show_about)
        self.more_button.setMenu(menu)
        row.addWidget(self.more_button)
        self.close_button = _icon_button(
            "cancel",
            "helpCloseButton",
            words.HELP_CLOSE(),
            "Close Help (Esc) and return to where you were.",
        )
        self.close_button.clicked.connect(self.close_panel)
        row.addWidget(self.close_button)
        return header

    @staticmethod
    def _menu_action(menu: QMenu, text: str, object_name: str) -> QAction:
        action = menu.addAction(text)
        action.setObjectName(object_name)
        return action

    def _build_search_view(self) -> QWidget:
        view = QWidget()
        view.setObjectName("helpSearchView")
        layout = QVBoxLayout(view)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        filters = QWidget()
        filters.setObjectName("helpSearchFilters")
        filter_row = QHBoxLayout(filters)
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(0)
        self._filter_group = QButtonGroup(self)
        self._filter_group.setExclusive(True)
        self.filter_buttons: dict[SearchFilter, QPushButton] = {}
        for key, text in _FILTERS:
            button = QPushButton(text)
            button.setObjectName("helpSearchFilter")
            button.setProperty("documentationLink", True)
            button.setProperty("filter", key)
            button.setCheckable(True)
            button.setChecked(key == "all")
            button.setAutoDefault(False)
            button.setAccessibleName(f"Show {text.lower()}" if key != "all" else "Show all results")
            button.clicked.connect(partial(self.set_search_filter, key))
            self._filter_group.addButton(button)
            filter_row.addWidget(button)
            self.filter_buttons[key] = button
        filter_row.addStretch(1)
        layout.addWidget(filters)
        self.page_chip = QPushButton()
        self.focus_chip = QPushButton()
        chips: tuple[tuple[QPushButton, Literal["page", "focus"], str], ...] = (
            (self.page_chip, "page", "helpSearchPageChip"),
            (self.focus_chip, "focus", "helpSearchFocusChip"),
        )
        for chip, kind, name in chips:
            chip.setObjectName(name)
            chip.setProperty("helpChip", True)
            chip.setProperty("documentationLink", True)
            chip.setCheckable(True)
            chip.setAutoDefault(False)
            chip.clicked.connect(partial(self._toggle_scope, kind))
        self.chips = _wrap_row([self.page_chip, self.focus_chip], 6)
        layout.addWidget(self.chips)
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(6)
        self.search_status = QLabel("")
        self.search_status.setObjectName("helpSearchStatus")
        self.search_status.setAccessibleName("Help search result count")
        self.search_status.setWordWrap(True)
        status_row.addWidget(self.search_status, 1)
        keys_hint = KeyHint(KeyHintSpec(("Up", "Down", "Enter"), "Move and open"))
        keys_hint.setObjectName("helpSearchKeys")
        # Three caps side by side: no joining plus signs (they are three keys, not a chord).
        for join in keys_hint.findChildren(QLabel, "keyHintJoin"):
            join.hide()
        status_row.addWidget(keys_hint, 0)
        layout.addLayout(status_row)
        self.search_scroll = QScrollArea()
        self.search_scroll.setObjectName("helpSearchScroll")
        self.search_scroll.setWidgetResizable(True)
        self.search_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.search_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.search_scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.search_results = QWidget()
        self.search_results.setObjectName("helpSearchResults")
        self.search_results.setAccessibleName("Matching Help topics, settings and keys")
        self.results_layout = QVBoxLayout(self.search_results)
        self.results_layout.setContentsMargins(0, 0, 6, 0)
        self.results_layout.setSpacing(2)
        self.search_scroll.setWidget(self.search_results)
        layout.addWidget(self.search_scroll, 1)
        return view

    def _build_footer(self) -> QFrame:
        # 0.8.58: the way to the full guide stays in view under every page and the search.
        footer = QFrame()
        footer.setObjectName("helpFooter")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(0, 10, 0, 0)
        footer_layout.setSpacing(8)
        self.full_guide_button = QPushButton(words.HELP_GUIDE())
        self.full_guide_button.setObjectName("helpFullGuideButton")
        # A book (ui/action_icons.py), as every other way into the guide.
        self.full_guide_button.setProperty("actionIcon", "docs")
        self.full_guide_button.clicked.connect(self.open_full_guide)
        footer_layout.addWidget(self.full_guide_button)
        footer_layout.addWidget(KeyHint(FULL_GUIDE_KEY), 0)
        self.full_guide_place = ElidedLabel("", "helpFullGuidePlace")
        self.full_guide_place.setAlignment(Qt.AlignmentFlag.AlignRight)
        footer_layout.addWidget(self.full_guide_place, 1)
        return footer

    def show_about(self) -> None:
        """Open About BeatNeat (the version and the license notice)."""

        from beatneat.ui.about_dialog import AboutDialog

        dialog = AboutDialog(self.window())
        self._about = dialog
        dialog.open()

    # -- state --------------------------------------------------------------------------------

    @property
    def page_kind(self) -> PageKind:
        return self._page.kind

    @property
    def topic_id(self) -> str:
        """The topic shown (a setting's page: empty)."""

        return self._page.topic_id

    @property
    def setting_references(self) -> tuple[SettingReference, ...]:
        """The settings whose explanation is shown (other pages: empty)."""

        return self._page.references

    @property
    def page_title(self) -> str:
        return self._page.title

    @property
    def contextual(self) -> bool:
        return self._contextual

    @property
    def return_focus_target(self) -> QWidget | None:
        """Where Escape returns the focus (the Assistant hand-off passes it on)."""

        target = self._return_focus
        return target if target is not None and shiboken6.isValid(target) else None

    @property
    def full_guide_target(self) -> str:
        """Where "Open the full guide" opens: the highlighted search result while searching,
        else the page shown (``full_guide_target``)."""

        return self._full_guide_place()[0]

    def open_full_guide(self) -> None:
        """Open the full guide at the matching place (the button and Ctrl+F1)."""

        self.full_guide_requested.emit(self.full_guide_target)

    def _full_guide_place(self) -> tuple[str, str, str]:
        """(where the full guide opens, the place's name for the button's tooltip, its short
        name for the footer)."""

        result = self.current_result
        page = self._page
        references: tuple[SettingReference, ...] = ()
        name = ""
        if result is not None and result.setting is not None:
            references, name = (result.setting,), result.setting.topic
        elif result is None and page.kind == "setting":
            references = page.references
            name = page.setting_topic or _setting_topic(references)
        target = full_guide_target(result.topic_id if result else page.topic_id, references)
        if references:
            return target, f"{name}'s entry in Settings in detail", name
        topic = help_topic(target)
        # The footer names a workspace by its place ("at Review"); the tooltip names it in full.
        short = topic_place(topic) if is_workspace_topic(topic.topic_id) else topic.title
        return target, topic.title, short

    def _sync_full_guide(self, *_args: object) -> None:
        _target, place, short = self._full_guide_place()
        tip = f"Open the full guide at {place} ({FULL_GUIDE_KEY.text})."
        self.full_guide_button.setToolTip(tip)
        self.full_guide_button.setAccessibleDescription(tip)
        self.full_guide_place.setText(
            words.HELP_AT(page=words.REVIEW_NAME() if _target == "review" else short)
        )

    # -- what the panel reads from the window ---------------------------------------------------

    def _settings(self) -> UserSettings:
        try:
            return self._current_settings()
        except Exception:  # a window mid-change: the defaults still explain the setting
            return default_settings()

    def set_context(
        self,
        workspace_topic: str,
        *,
        focus_topic: str = "",
        focus_references: tuple[SettingReference, ...] = (),
    ) -> None:
        """The workspace's topic and what the focused control opens: the search's chips."""

        self._context_topic = help_topic(workspace_topic).topic_id
        if focus_references:
            self._focus_page = _Page("setting", references=tuple(focus_references))
        elif focus_topic and help_topic(focus_topic).topic_id != self._context_topic:
            self._focus_page = _Page("topic", help_topic(focus_topic).topic_id)
        else:
            self._focus_page = None
        self._sync_chips()

    # -- opening and closing ------------------------------------------------------------------

    def open_panel(self, *, return_focus: QWidget | None = None, focus: bool = True) -> None:
        """Show the panel; Escape or Close returns the focus to ``return_focus``."""

        if return_focus is not None and not self.isAncestorOf(return_focus):
            self._return_focus = return_focus
        self.show()
        if self._show_timer.isActive():
            # The explicit open returns with its first frame ready, after showEvent unwinds.
            self._show_timer.stop()
            self._prepare_visible()
        if focus:
            self._focus_page_control()

    def close_panel(self) -> None:
        if self.isHidden():
            return
        self.hide()
        self.closed.emit()
        target = self._return_focus
        self._return_focus = None
        if target is not None and shiboken6.isValid(target) and not target.isHidden():
            target.setFocus(Qt.FocusReason.OtherFocusReason)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Escape from any control of the panel (the shortcut needs an active window).
        if event.key() == Qt.Key.Key_Escape and not event.modifiers():
            event.accept()
            self.close_panel()
            return
        super().keyPressEvent(event)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._watch_window()
        self._show_timer.start()

    def _prepare_visible(self) -> None:
        if not self.isVisible():
            return
        self._apply_width()
        if self._dirty or self._stale():
            self._render()
        if not self._warmed:
            # The search's index (about 90 ms) is built off the GUI thread before the first
            # search needs it.
            self._warmed = True
            self._warm_runner.start("warm", lambda _progress: warm_search_index())
        self.shown.emit()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._unwatch_window()
        self._width_timer.stop()
        self._show_timer.stop()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # A new theme or Text size: the page is built again (when it next shows, if hidden).
        if event.type() == QEvent.Type.StyleChange:
            if self.isHidden():
                self._dirty = True
            else:
                self._restyle.start()

    def _stale(self) -> bool:
        """Whether the page shown says less than it should now: a value it shows changed, or
        the panel crossed the height at which a page lists every key."""

        if self._rendered_tall != (self._height() >= TALL_PANEL):
            return True
        settings = self._settings()
        return any(
            getattr(settings, field, None) != value for field, value in self._shown_values.items()
        )

    def refresh_values(self) -> None:
        """Settings were saved: a page showing a value that changed is built again, where the
        reader was (a hidden one when it next shows)."""

        if (rows := self.content.findChild(RelatedSettings)) is not None:
            rows.set_settings(self._settings())
        if not self._shown_values or not self._stale():
            return
        if self.isHidden():
            self._dirty = True
            return
        bar = self.page_scroll.verticalScrollBar()
        position = bar.value()
        self._render()
        self.ensure_built()
        QTimer.singleShot(0, self, lambda: bar.setValue(position))

    def _restyled(self) -> None:
        # A new theme or Text size: the page is built again in its sizes and colours (a grid
        # restyled in place kept the old text size's column widths).
        self._render()
        if self._groups is not None and self.search_box.text().strip():
            self._show_results(self._groups)

    def _focus_page_control(self) -> None:
        if self._page.kind == "setting":
            if self._dirty:
                self._render(force=True)
            target = self.content.findChild(QPushButton, "helpOpenSettingLink")
            if target is not None:
                target.setFocus(Qt.FocusReason.OtherFocusReason)
                return
        self.search_box.setFocus(Qt.FocusReason.OtherFocusReason)

    # -- the width (option C) ---------------------------------------------------------------------

    @property
    def preferred_width(self) -> int:
        """The width the user chose (or the default), before a narrow window takes room."""

        return self._preferred_width

    def set_panel_width(self, width: int) -> None:
        """Use ``width`` (kept within 360 and 560); a narrow window still gives the workspace
        its room first."""

        self._preferred_width = max(MIN_WIDTH, min(MAX_WIDTH, int(width)))
        self._apply_width()

    def _height(self) -> int:
        """The panel's height, or the height the window gives it while it is being shown."""

        window = self.window()
        if window is self or window is None:
            return self.height()
        # The top bar and the activity strip take about 110 pixels of the window (a hidden
        # panel keeps the height of the window it last showed in).
        return window.height() - 110

    def _room(self) -> int:
        window = self.window()
        if window is self or window is None:
            return MAX_WIDTH
        return max(MIN_WIDTH, window.width() - WORKSPACE_ROOM)

    def _apply_width(self) -> None:
        width = max(MIN_WIDTH, min(self._preferred_width, MAX_WIDTH, self._room()))
        if width != self.width() or self.minimumWidth() != width:
            self.setFixedWidth(width)

    def _drag_width(self, width: int) -> None:
        self._preferred_width = max(MIN_WIDTH, min(MAX_WIDTH, self._room(), int(width)))
        self._apply_width()

    def _commit_width(self, _width: int) -> None:
        self.width_changed.emit(self._preferred_width)

    def _watch_window(self) -> None:
        window = self.window()
        if window is not self and window is not self._watched_window:
            self._unwatch_window()
            window.installEventFilter(self)
            self._watched_window = window

    def _unwatch_window(self) -> None:
        window = self._watched_window
        self._watched_window = None
        if window is not None and shiboken6.isValid(window):
            window.removeEventFilter(self)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.edge.setGeometry(0, 0, self.edge.width(), self.height())
        self.edge.raise_()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._watched_window and event.type() == QEvent.Type.Resize:
            self._width_timer.start()
        elif watched is self.search_box and isinstance(event, QKeyEvent):
            if event.type() == QEvent.Type.KeyPress and self._search_key(event):
                return True
        elif (
            isinstance(watched, ResultRow)
            and isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
            and watched in self._rows
            and self._search_key(event)
        ):
            # Up and Down on a result row move to the next row (Tab reaches the rows too).
            self._rows[self._current_row].setFocus(Qt.FocusReason.TabFocusReason)
            return True
        return super().eventFilter(watched, event)

    # -- pages --------------------------------------------------------------------------------

    def show_topic(self, topic_id: str, *, contextual: bool = False) -> None:
        """Show one topic (an unknown id shows the overview)."""

        topic = help_topic(topic_id)
        if contextual:
            self._context_topic = topic.topic_id
        self._go(_Page("topic", topic.topic_id), contextual=contextual)

    def show_setting(
        self,
        references: tuple[SettingReference, ...],
        *,
        topic: str = "",
        contextual: bool = False,
    ) -> None:
        """Show the informational of one Settings row (one or two settings), named ``topic``
        (default: the first setting's name)."""

        if references:
            self._go(
                _Page("setting", references=references, setting_topic=topic),
                contextual=contextual,
            )

    def show_settings_list(self, topic_id: str) -> None:
        self._go(_Page("settings", help_topic(topic_id).topic_id), contextual=False)

    def follow_workspace(self, topic_id: str) -> None:
        """A new workspace: a contextual page follows it; a page the user chose stays."""

        self._context_topic = help_topic(topic_id).topic_id
        self._focus_page = None
        self._sync_chips()
        if self._contextual and self._page != _Page("topic", topic_id):
            self._history.clear()
            self._forward.clear()
            self._page = _Page("topic", help_topic(topic_id).topic_id)
            self._render()

    def go_back(self) -> None:
        if not self._history:
            return
        self._forward.append(self._page)
        self._page = self._history.pop()
        self._move_done()

    def go_forward(self) -> None:
        if not self._forward:
            return
        self._history.append(self._page)
        self._page = self._forward.pop()
        self._move_done()

    def _move_done(self) -> None:
        self._contextual = False
        self._clear_search()
        self._render()
        if not self.isHidden():
            self._focus_page_control()

    def _go(self, page: _Page, *, contextual: bool) -> None:
        self._clear_search()
        if page == self._page:
            # The page shown already: it stays as it is (scroll position included).
            self._contextual = contextual
            if contextual:
                self._history.clear()
                self._forward.clear()
                self._sync_header()
            return
        if contextual:
            self._history.clear()
        else:
            self._history.append(self._page)
            del self._history[:-20]
        self._forward.clear()
        focus = QApplication.focusWidget()
        had_focus = focus is not None and self.isAncestorOf(focus)
        self._page = page
        self._contextual = contextual
        self._render()
        if had_focus:
            # The link that had the focus is gone with its page: keep the keyboard in Help.
            self._focus_page_control()

    # -- building a page ------------------------------------------------------------------------

    def ensure_built(self) -> None:
        """Build the page shown now, all of it (it is otherwise finished after the first
        frame, or when the panel first shows)."""

        if self._dirty:
            self._render(force=True)
        self._finish(self._generation)

    def _render(self, *, force: bool = False) -> None:
        self._sync_header()
        self._sync_full_guide()
        if self.isHidden() and not force:
            self._dirty = True
            return
        self._dirty = False
        self._generation += 1
        self._clear_content()
        self._rendered_tall = self._height() >= TALL_PANEL
        page = self._page
        if page.kind == "setting":
            self._rest = self._setting_page(page.references, page.setting_topic)
        elif page.kind == "settings":
            self._rest = self._settings_list_page(help_topic(page.topic_id))
        else:
            self._rest = self._topic_page(help_topic(page.topic_id))
        self.page_scroll.verticalScrollBar().setValue(0)
        self._sync_full_guide()
        self._fit_page()
        generation = self._generation
        QTimer.singleShot(0, self, lambda: self._finish(generation))

    def _finish(self, generation: int) -> None:
        if generation != self._generation or not self._rest:
            return
        rest, self._rest = self._rest, []
        self.content.setUpdatesEnabled(False)
        try:
            for build in rest:
                build()
            self.content_layout.addStretch(1)
            self._fit_page()
        finally:
            self.content.setUpdatesEnabled(True)
        self._order_tabs()

    def _fit_page(self) -> None:
        """Lay out newly inserted parts before the scroll area paints them."""

        if not self.content.isVisible():
            return
        # Qt normally shows a layout's new widgets in the next turn. Until then they
        # contribute no height and the first paint compresses every card into one screen.
        for widget in layout_widgets(self.content_layout):
            if widget.isHidden():
                widget.show()
        self.content_layout.activate()
        # Recompute the height at the viewport width left by the scrollbar. Send just
        # this layout request, without processing unrelated input or worker callbacks.
        QApplication.sendEvent(self.page_scroll, QEvent(QEvent.Type.LayoutRequest))

    def _clear_content(self) -> None:
        self._rest = []
        self._tail = None
        self._shown_values = {}
        while self.content_layout.count():
            item = self.content_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                # Detached at once (a later find sees only the page shown), deleted later.
                widget.setParent(None)
                widget.deleteLater()

    def _order_tabs(self) -> None:
        # The page's controls are built after the footer: Tab reaches the footer after them.
        focusable = [
            widget
            for widget in self.content.findChildren(QWidget)
            if widget.focusPolicy() & Qt.FocusPolicy.TabFocus
        ]
        if focusable:
            QWidget.setTabOrder(focusable[-1], self.full_guide_button)

    def _sync_header(self) -> None:
        page = self._page
        back = self._history[-1].title if self._history else ""
        forward = self._forward[-1].title if self._forward else ""
        self.back_button.setEnabled(bool(back))
        self.back_button.setAccessibleName(f"Back to {back}" if back else "Back")
        self.back_button.setToolTip(f"Back to {back} (Alt+Left)" if back else "Back (Alt+Left)")
        self.forward_button.setEnabled(bool(forward))
        self.forward_button.setAccessibleName(f"Forward to {forward}" if forward else "Forward")
        self.forward_button.setToolTip(
            f"Forward to {forward} (Alt+Right)" if forward else "Forward (Alt+Right)"
        )
        if self.search_box.text().strip():
            scope = self._scope()
            self._set_crumb("Search", f"· {scope.name}" if scope else "· all of Help")
        elif page.kind == "setting":
            parts = location(page.references[0]).split(" → ")
            self._set_crumb(parts[0], f" {_CRUMB} ".join(["", *parts[1:-1]]).strip())
        else:
            topic = help_topic(page.topic_id)
            place = topic_place(topic)
            if page.kind == "settings":
                rest = f"{_CRUMB} {topic.title} {_CRUMB} Settings"
            elif topic.topic_id == self._context_topic and is_workspace_topic(topic.topic_id):
                rest = "· this page"
            elif place != topic.title:
                rest = f"{_CRUMB} {topic.title}"
            else:
                rest = ""
            if page.kind == "topic" and topic.topic_id == "review":
                place = words.REVIEW_NAME()
                rest = (
                    words.HELP_CRUMB()
                    if topic.topic_id == self._context_topic
                    else f"{_CRUMB} {words.HELP_TITLE()}"
                )
            self._set_crumb(place, rest)

    def _set_crumb(self, place: str, rest: str) -> None:
        self.crumb_place.setText(place)
        self.crumb_rest.setText(rest)
        self.setAccessibleDescription(f"{place} {rest}".strip())

    # -- the parts of a page --------------------------------------------------------------------

    def _add(self, widget: QWidget) -> QWidget:
        """Add a part to the page, before its tail (the "Still unsure?" row, built with the
        first frame so its buttons are there at once, stays last)."""

        tail = self._tail
        index = self.content_layout.indexOf(tail) if tail is not None else -1
        if index >= 0:
            self.content_layout.insertWidget(index, widget)
        else:
            self.content_layout.addWidget(widget)
        return widget

    def _add_widget(self, widget: QWidget) -> None:
        self._add(widget)

    def _set_tail(self, widget: QWidget) -> None:
        self._tail = None
        self._add(widget)
        self._tail = widget

    def _title_block(self, icon_name: str, title: str, caption: str) -> None:
        block = QWidget()
        block.setObjectName("helpTitleBlock")
        row = QHBoxLayout(block)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        row.addWidget(tile(icon_name, 36), 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(2)
        heading = label(title, "helpTopicTitle")
        heading.setAccessibleName(title)
        text.addWidget(heading)
        if caption:
            text.addWidget(label(caption, "helpCaption"))
        row.addLayout(text, 1)
        self._add(block)

    def _answer(self, text: str) -> None:
        self._add(label(text, "helpTopicAnswer", rich_text=True, selectable=True))

    def _points(self, points: tuple[str, ...]) -> None:
        shown = [point for point in points if point]
        if not shown:
            return
        box = QWidget()
        box.setObjectName("helpPoints")
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        for point in shown:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            glyph = QLabel()
            glyph.setObjectName("helpPointGlyph")
            glyph.setFixedSize(16, 18)
            set_action_icon(glyph, "check", size=14)
            row.addWidget(glyph, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(label(point, "helpTopicPoint", selectable=True), 1)
            column.addLayout(row)
        self._add(box)

    def _section(
        self, title: str, link: tuple[str, str, str, Callable[[], None]] | None = None
    ) -> QVBoxLayout:
        """A titled part of the page; returns the layout its contents go in."""

        section = QWidget()
        section.setObjectName("helpSection")
        section.setAccessibleName(title)
        column = QVBoxLayout(section)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        header = WrappingRowLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        heading = QLabel(title.upper())
        heading.setObjectName("helpSectionLabel")
        heading.setAccessibleName(title)
        header.addWidget(heading)
        if link is not None:
            text, object_name, tip, slot = link
            button = HelpLink(text, object_name, tip)
            button.setProperty("small", True)
            button.clicked.connect(slot)
            header.addStretch()
            header.addWidget(button)
        column.addLayout(header)
        self._add(section)
        return column

    # -- a topic --------------------------------------------------------------------------------

    def _topic_caption(self, topic: HelpTopic) -> str:
        parts: list[str] = []
        if is_workspace_topic(topic.topic_id):
            parts.append(words.HELP_PAGE() if topic.topic_id == self._context_topic else "Page")
        elif topic.topic_id.startswith("tool-"):
            parts.append("Tool")
        else:
            parts.append("Topic")
        if topic.keys:
            parts.append(words.HELP_KEYS(n=len(topic.keys)))
        count = len(topic.settings)
        if count:
            parts.append(words.HELP_SETTINGS(n=count))
        return " · ".join(parts)

    def _topic_page(self, topic: HelpTopic) -> list[Callable[[], None]]:
        from html import escape

        from beatneat.ui import messages_help_routes as routes
        from beatneat.ui.documentation_workspace import section_title

        card = topic_card(topic.topic_id, topic.intro, display=True)
        title = section_title(topic.topic_id) or topic.title
        self._title_block(topic.icon_name, title, self._topic_caption(topic))

        facts = topic.directions()
        for heading, detail in (
            (routes.WHERE, facts.where),
            (routes.HELP_ROUTE_CHANGES, facts.changes),
            (routes.HELP_ROUTE_UNDO, facts.undo),
        ):
            name = heading()
            markup = f"<b>{escape(name)}</b><br>{escape(detail)}"
            line = label(markup, "helpDirection", selectable=True)
            line.setTextFormat(Qt.TextFormat.RichText)
            line.setAccessibleName(name + "\n" + detail)
            self._add(line)
        self._answer(card.answer)
        self._points(card.points)
        rest: list[Callable[[], None]] = []
        if topic.topic_id == STATE_BADGES_TOPIC_ID:
            # The Legend brings its own introduction.
            rest.append(lambda: self._add_widget(LegendView()))
        rest.append(lambda: self._keys_section(topic))
        rest.append(lambda: self._related_sections(topic))
        self._set_tail(self._still_unsure_row(topic.title, topic.topic_id))
        return rest

    def _keys_section(self, topic: HelpTopic) -> None:
        own = REVIEW_KEYS if topic.topic_id == "review" else topic.keys
        workspace = is_workspace_topic(topic.topic_id) or topic.topic_id == HELP_TOPIC_ID
        if not own and not workspace:
            return
        specs = own or EVERYWHERE_KEYS
        title = (
            words.KEYS_PAGE()
            if own and is_workspace_topic(topic.topic_id)
            else "Keys"
            if own
            else "Keys everywhere"
        )
        everywhere: list[QWidget] = []

        def toggle_everywhere() -> None:
            if not everywhere:
                heading = QLabel("KEYS EVERYWHERE")
                heading.setObjectName("helpSectionLabel")
                heading.setAccessibleName("Keys everywhere")
                everywhere.extend((heading, _key_grid(EVERYWHERE_KEYS)))
                for widget in everywhere:
                    column.addWidget(widget)
                self._order_tabs()
                return
            shown = everywhere[0].isHidden()
            for widget in everywhere:
                widget.setVisible(shown)

        link = (
            (
                words.KEYS_ALL(),
                "helpEverywhereKeysLink",
                "Show the keys every page shares.",
                toggle_everywhere,
            )
            if own and workspace
            else None
        )
        column = self._section(title, link)
        limit = (
            len(specs) if len(specs) <= KEYS_SHOWN or self._height() >= TALL_PANEL else KEYS_SHOWN
        )
        grid = _key_grid(specs[:limit])
        column.addWidget(grid)
        if limit < len(specs):
            more = HelpLink(
                words.KEY_ALL(n=len(specs)), "helpShowAllKeysLink", "List every key of this page."
            )
            more.setProperty("small", True)

            def show_all() -> None:
                index = column.indexOf(grid)
                full = _key_grid(specs)
                column.insertWidget(index, full)
                grid.hide()
                grid.setParent(None)
                grid.deleteLater()
                more.hide()
                self._order_tabs()

            more.clicked.connect(show_all)
            column.addWidget(more, 0, Qt.AlignmentFlag.AlignLeft)

    def _related_sections(self, topic: HelpTopic) -> None:
        settings_cards: tuple[str, ...] = ()
        for relation, ids in topic.related:
            if relation == "Settings":
                settings_cards = ids
                continue
            column = self._section(relation)
            for index, related_id in enumerate(ids):
                column.addWidget(
                    self._topic_card_link(related_id, accent=relation == "Do next" and not index)
                )
        self._words_section(topic)
        self._settings_section(topic, settings_cards)

    def _topic_card_link(self, topic_id: str, *, accent: bool = False) -> HelpCard:
        related = help_topic(topic_id)
        card = HelpCard(
            related.title,
            topic_card(related.topic_id, related.intro, display=True).blurb,
            related.icon_name,
            accent=accent,
        )
        card.setProperty("topicId", related.topic_id)
        card.clicked.connect(lambda _checked=False, rid=related.topic_id: self.show_topic(rid))
        return card

    def _settings_section(self, topic: HelpTopic, cards: tuple[str, ...]) -> None:
        if not topic.settings and not cards:
            return
        title = (
            "Settings for this page"
            if is_workspace_topic(topic.topic_id)
            else "Settings for this topic"
        )
        column = self._section(title if topic.settings else "Settings")
        if topic.settings:
            column.addWidget(
                RelatedSettings(
                    topic.topic_id,
                    topic.settings,
                    self._settings(),
                    self._open_related_setting,
                    direct=False,
                )
            )
        for topic_id in cards:
            column.addWidget(self._topic_card_link(topic_id))

    def _open_related_setting(self, item: RelatedSetting) -> None:
        if item.reference is not None:
            self.show_setting((item.reference,))
        else:
            self.setting_requested.emit(item.link.tab, item.link.control)

    def _setting_row(
        self,
        reference: SettingReference,
        settings: UserSettings,
        object_name: str = "helpSettingRow",
    ) -> HelpValueRow:
        value = current_value(settings, reference)
        self._shown_values[reference.field] = value
        row = HelpValueRow(reference.topic, value_words(reference, value), object_name=object_name)
        row.setProperty("fieldName", reference.field)
        row.setAccessibleDescription(" ".join(reference.governs.split()).replace("`", ""))
        row.clicked.connect(lambda _checked=False, ref=reference: self.show_setting((ref,)))
        return row

    def _words_section(self, topic: HelpTopic) -> None:
        words = related_words(topic.topic_id)
        if not words:
            return
        column = self._section("Words used here")
        chips: list[QWidget] = []
        for word, anchor in words:
            chip = HelpLink(word, "helpRelatedWordLink", f"Open the glossary entry for {word}.")
            chip.setProperty("helpChip", True)
            chip.clicked.connect(
                lambda _checked=False, target=anchor: self.full_guide_requested.emit(target)
            )
            chips.append(chip)
        column.addWidget(_wrap_row(chips, 6))

    def _still_unsure_row(self, about: str, topic_id: str = "") -> QWidget:
        """ "Still unsure?": the Assistant (with what Help shows) or the tour; nothing is
        recorded or sent from here."""

        row = QFrame()
        row.setObjectName("helpStillUnsure")
        column = QVBoxLayout(row)
        column.setContentsMargins(0, 10, 0, 0)
        column.setSpacing(6)
        buttons: list[QWidget] = [label("Still unsure?", "helpCaption", wrap=False)]
        if self._assistant_offered():
            ask = QPushButton("Ask the Assistant")
            ask.setObjectName("helpAssistantButton")
            ask.setProperty("actionIcon", "assistant")
            ask.setAutoDefault(False)
            ask.setToolTip(
                f"Open the Assistant in Help's place, about {about}. Nothing is sent until you "
                "press Send."
            )
            set_action_icon(ask, "assistant", size=16)
            ask.clicked.connect(lambda: self.assistant_requested.emit(about))
            buttons.append(ask)
        tour = QPushButton("Take the tour")
        tour.setObjectName("helpTourLink")
        tour.setProperty("documentationLink", True)
        tour.setAutoDefault(False)
        tour.setToolTip(
            "A short guided tour of the main controls; it can resume where you stopped."
        )
        tour.clicked.connect(self.tour_requested)
        buttons.append(tour)
        if topic_id in _SETUP_LINK_TOPICS:
            setup = QPushButton(words.SETUP_TITLE())
            setup.setObjectName("helpSetupLink")
            setup.setProperty("documentationLink", True)
            setup.setAutoDefault(False)
            setup.setToolTip(
                "Choose music folders, identification and Plex step by step. Setup never "
                "changes your music files."
            )
            setup.clicked.connect(self.setup_requested)
            buttons.append(setup)
        column.addWidget(_wrap_row(buttons, 8))
        return row

    def _assistant_offered(self) -> bool:
        try:
            return bool(self._assistant_available())
        except Exception:
            return False

    # -- a setting ------------------------------------------------------------------------------

    def _setting_page(
        self, references: tuple[SettingReference, ...], name: str
    ) -> list[Callable[[], None]]:
        first = references[0]
        topic = name or _setting_topic(references)
        self._title_block(_group_icon(first), topic, portability_words(first.field))
        settings = self._settings()
        several = len(references) > 1
        for index, reference in enumerate(references):
            if several:
                self._add(label(reference.topic, "helpSettingSubtitle"))
            self._answer(setting_answer(reference))
            self._value_box(reference, settings, go_to=index == 0)
        rest: list[Callable[[], None]] = []
        for reference in references:
            rest.append(partial(self._setting_rest, reference, settings, several))
        self._set_tail(self._still_unsure_row(topic))
        return rest

    def _value_box(
        self, reference: SettingReference, settings: UserSettings, *, go_to: bool
    ) -> None:
        values = setting_values(settings, reference)
        self._shown_values[reference.field] = current_value(settings, reference)
        box = QFrame()
        box.setObjectName("helpSettingValues")
        box.setAccessibleName(
            f"Now {values.now}. Default {values.default}. Profile: {values.profile}."
        )
        column = QVBoxLayout(box)
        # Keep all three values inside the 360 px panel at Large, including its scrollbar.
        column.setContentsMargins(8, 10, 8, 10)
        column.setSpacing(8)
        grid_widget = QWidget()
        grid_widget.setObjectName("helpValueGrid")
        grid = QGridLayout(grid_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        now = label(values.now, "helpNowValue")
        now.setProperty("isDefault", values.is_default)
        for column_index, (caption, value) in enumerate(
            (
                ("Now", now),
                ("Default", label(values.default, "helpDefaultValue")),
                ("Profile", label(values.profile, "helpProfileValue")),
            )
        ):
            grid.addWidget(label(caption, "helpValueCaption", wrap=False), 0, column_index)
            grid.addWidget(value, 1, column_index, Qt.AlignmentFlag.AlignTop)
        grid.setColumnStretch(2, 1)
        column.addWidget(grid_widget)
        if go_to:
            button = QPushButton("Go to this setting")
            button.setObjectName("helpOpenSettingLink")
            button.setAutoDefault(False)
            button.setProperty("documentationLink", True)
            button.setToolTip(f"Open {location(reference)} and focus it.")
            set_action_icon(button, "settings", size=16)
            button.clicked.connect(
                lambda: self.setting_requested.emit(reference.tab, reference.control)
            )
            column.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        self._add(box)

    def _setting_rest(
        self, reference: SettingReference, settings: UserSettings, several: bool
    ) -> None:
        details = reference.details
        prefix = f"{reference.topic}: " if several else ""
        if details is not None:
            value = current_value(settings, reference)
            column = self._section(f"{prefix}Choices")
            for option in details.options:
                name, tag = choice_parts(option)
                column.addWidget(
                    ChoiceCard(
                        name,
                        tag,
                        plain_prose(option.effect, reference),
                        current=is_current_choice(option, reference, value),
                    )
                )
            column = self._section(f"{prefix}When to change it")
            column.addWidget(
                label(plain_prose(details.when_to_change, reference), "helpBody", rich_text=True)
            )
            self._add(self._never_changes(plain_prose(details.safety, reference)))
            related = works_with(details, reference.field)
            if related or details.interactions.strip():
                column = self._section(f"{prefix}Works with")
                for item in related:
                    column.addWidget(self._setting_row(item, settings, "helpWorksWithRow"))
                if details.interactions.strip():
                    column.addWidget(
                        label(
                            plain_prose(details.interactions, reference),
                            "helpCaption",
                            rich_text=True,
                        )
                    )
        self._add(self._folds(reference))

    def _never_changes(self, text: str) -> QFrame:
        callout = QFrame()
        callout.setObjectName("helpNeverChanges")
        row = QHBoxLayout(callout)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(10)
        glyph = QLabel()
        glyph.setObjectName("helpCalloutGlyph")
        glyph.setFixedSize(16, 18)
        set_action_icon(glyph, "shield", size=16)
        row.addWidget(glyph, 0, Qt.AlignmentFlag.AlignTop)
        shown = label(text, "helpCalloutText", rich_text=True)
        shown.setText(f"<b>Never changes:</b> {shown.text()}")
        shown.setAccessibleName(f"Never changes: {shown.accessibleName()}")
        row.addWidget(shown, 1)
        return callout

    def _folds(self, reference: SettingReference) -> QWidget:
        details = reference.details
        box = QWidget()
        box.setObjectName("helpFolds")
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        folds: list[tuple[str, str, str]] = []
        if details is not None:
            folds.append(
                ("What it decides", plain_prose(details.decides, reference), "helpDecidesFold")
            )
            folds.append(
                ("Why this default", plain_prose(details.default, reference), "helpDefaultFold")
            )
            if details.example.strip():
                folds.append(
                    ("Example", plain_prose(details.example, reference), "helpExampleFold")
                )
        for title, text, object_name in folds:
            fold = HelpFold(title, text, partial(_fold_text, text), object_name)
            column.addWidget(fold)
        scripts = HelpFold(
            "For scripts",
            reference.field,
            lambda: self._scripts_body(reference),
            "helpScriptsFold",
        )
        column.addWidget(scripts)
        return box

    def _scripts_body(self, reference: SettingReference) -> QWidget:
        body = QWidget()
        body.setObjectName("helpScriptsBody")
        column = QVBoxLayout(body)
        column.setContentsMargins(24, 0, 0, 8)
        column.setSpacing(6)
        column.addWidget(label(f"Setting key: `{reference.field}`", "helpCaption", rich_text=True))
        details = reference.details
        if details is not None and details.options:
            summary = choices_summary(details)
            if summary:
                column.addWidget(label(f"Values: {summary}", "helpCaption", rich_text=True))
        column.addWidget(
            label(
                "Scripts, the command line, the HTTP API and MCP read and change it by this name.",
                "helpCaption",
            )
        )
        copy = SettingScriptNameButton()
        copy.setProperty("documentationLink", True)
        copy.set_references((reference,))
        column.addWidget(copy, 0, Qt.AlignmentFlag.AlignLeft)
        return body

    # -- the settings of a topic ----------------------------------------------------------------

    def _settings_list_page(self, topic: HelpTopic) -> list[Callable[[], None]]:
        count = len(topic.settings)
        self._title_block(
            topic.icon_name,
            f"Settings that govern {topic.title}",
            f"{count} {'setting' if count == 1 else 'settings'}",
        )
        self._answer(
            "Choose a setting to read what each choice does. Nothing changes until you save "
            "Settings."
        )

        def rows() -> None:
            settings = self._settings()
            column = self._section("Settings")
            for link in topic.settings:
                reference = setting_for_link(link)
                if reference is not None:
                    column.addWidget(self._setting_row(reference, settings, "helpSettingEntry"))
                    continue
                button = HelpLink(link.display, "helpSettingEntry", f"Open {link.display}.")
                button.clicked.connect(
                    lambda _checked=False, tab=link.tab, control=link.control: (
                        self.setting_requested.emit(tab, control)
                    )
                )
                column.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)

        return [rows]

    # -- search (option B's groups) ---------------------------------------------------------------

    @property
    def search_filter(self) -> SearchFilter:
        return self._filter

    @property
    def search_settled(self) -> bool:
        """Whether the results shown answer the words in the search box now."""

        query = " ".join(self.search_box.text().casefold().split())
        if not query:
            return True
        return (
            not self._search_timer.isActive()
            and not self._search_runner.busy
            and self._groups is not None
            and self._groups.query == query
            and self._searched == self._search_key_now()
        )

    @property
    def search_result_titles(self) -> tuple[str, ...]:
        """The titles of the result rows shown, in order."""

        return tuple(result.title for result in self._row_results)

    @property
    def current_result(self) -> HelpSearchResult | None:
        """The highlighted result (Enter opens it), or None."""

        if not self.search_box.text().strip() or not 0 <= self._current_row < len(self._rows):
            return None
        return self._row_results[self._current_row]

    @property
    def result_rows(self) -> tuple[ResultRow, ...]:
        return tuple(self._rows)

    def set_current_result(self, index: int) -> None:
        if not self._rows:
            self._current_row = -1
        else:
            self._current_row = max(0, min(index, len(self._rows) - 1))
        for position, row in enumerate(self._rows):
            row.set_current(position == self._current_row)
        if 0 <= self._current_row < len(self._rows):
            self.search_scroll.ensureWidgetVisible(self._rows[self._current_row], 0, 24)
        self._sync_full_guide()

    def set_search_filter(self, key: SearchFilter, *_args: object) -> None:
        self._filter = key
        button = self.filter_buttons[key]
        if not button.isChecked():
            button.setChecked(True)
        if self._groups is not None:
            self._show_results(self._groups)

    def _scope(self) -> HelpScope | None:
        if self._scope_kind == "page":
            return page_scope(self._context_topic, f"This page · {self._page_chip_name()}")
        if self._scope_kind == "focus" and self._focus_page is not None:
            page = self._focus_page
            if page.kind == "setting":
                return setting_scope(page.references, f"Focused · {page.title[6:]}")
            return page_scope(page.topic_id, f"Focused · {help_topic(page.topic_id).title}")
        return None

    def _page_chip_name(self) -> str:
        topic = help_topic(self._context_topic)
        return topic_place(topic) if is_workspace_topic(topic.topic_id) else topic.title

    def _sync_chips(self) -> None:
        self.page_chip.setText(f"This page · {self._page_chip_name()}")
        self.page_chip.setToolTip("Search only what belongs to the page you are on.")
        self.page_chip.setChecked(self._scope_kind == "page")
        focus = self._focus_page
        if focus is None and self._scope_kind == "focus":
            self._scope_kind = ""
        self.focus_chip.setVisible(focus is not None)
        if focus is not None:
            name = (
                focus.title[len("About ") :]
                if focus.kind == "setting"
                else help_topic(focus.topic_id).title
            )
            self.focus_chip.setText(f"Focused · {name}")
            self.focus_chip.setToolTip(f"Search only what belongs to {name}.")
        self.focus_chip.setChecked(self._scope_kind == "focus")

    def _toggle_scope(self, kind: Literal["page", "focus"], *_args: object) -> None:
        self._scope_kind = "" if self._scope_kind == kind else kind
        self._sync_chips()
        self._sync_header()
        if self.search_box.text().strip():
            self._schedule_search(at_once=True)

    def _search_key_now(self) -> str:
        return f"{' '.join(self.search_box.text().casefold().split())}|{self._scope_kind}"

    def _search_text_changed(self, text: str) -> None:
        searching = bool(text.strip())
        self.search_view.setVisible(searching)
        self.page_scroll.setVisible(not searching)
        self._sync_header()
        if not searching:
            self._search_timer.stop()
            self._search_runner.discard()
            self._groups = None
            self._searched = ""
            self._clear_results()
            self._sync_full_guide()
            return
        self._sync_chips()
        self._schedule_search()

    def _schedule_search(self, *, at_once: bool = False) -> None:
        if at_once:
            self._search_timer.stop()
            self._start_search()
        else:
            self._search_timer.start()

    def _start_search(self) -> None:
        query = self.search_box.text()
        if not query.strip():
            return
        scope = self._scope()
        key = self._search_key_now()
        context = copy_context()

        def work(_progress: object) -> tuple[str, HelpSearchGroups]:
            return key, context.run(search_help_groups, query, scope=scope)

        runner = self._search_runner

        def start() -> None:
            runner.start("search", work)

        runner.replace_when_idle(start)

    def _search_finished(self, _phase: str, value: object) -> None:
        if not isinstance(value, tuple) or len(value) != 2:
            return
        key, groups = value
        if key != self._search_key_now() or not isinstance(groups, HelpSearchGroups):
            return  # the words changed since: a newer search follows
        self._groups = groups
        self._searched = key
        self._show_results(groups)

    def _search_failed(self, _phase: str, message: str) -> None:
        self.search_status.setText(f"The search failed: {message}")

    def _clear_results(self) -> None:
        self._rows = []
        self._row_results = []
        self._current_row = -1
        while self.results_layout.count():
            item = self.results_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _show_results(self, groups: HelpSearchGroups) -> None:
        self._clear_results()
        total = groups.total
        words = " ".join(groups.terms)
        self.search_status.setText(
            f"{total:,} {'result' if total == 1 else 'results'} for {words}"
            if total
            else f"No results for {words}"
        )
        for key, _text in _FILTERS:
            count = total if key == "all" else len(getattr(groups, key))
            self.filter_buttons[key].setText(
                f"{dict(_FILTERS)[key]} {count:,}" if key != "all" else "All"
            )
        mark = _theme_tokens().get("accent_bg", "#ECEEFB")
        settings = self._settings()
        shown_groups: tuple[tuple[SearchFilter, str, tuple[HelpSearchResult, ...]], ...] = (
            ("topics", "Topics", groups.topics),
            ("settings", "Settings", groups.settings),
            ("keys", "Keys", groups.keys),
        )
        self.search_results.setUpdatesEnabled(False)
        try:
            for key, title, results in shown_groups:
                if self._filter not in ("all", key) or not results:
                    continue
                limit = ALL_GROUP_ROWS if self._filter == "all" else GROUP_ROWS
                heading = QLabel(f"{title.upper()} · {len(results):,}")
                heading.setObjectName("helpSectionLabel")
                heading.setAccessibleName(f"{title}, {len(results):,}")
                self.results_layout.addWidget(heading)
                for result in results[:limit]:
                    row = self._result_row(result, groups.terms, mark, settings)
                    self.results_layout.addWidget(row)
                left = len(results) - limit
                if left > 0:
                    if self._filter == "all":
                        more = HelpLink(
                            f"{left:,} more {title.lower()}",
                            "helpSearchMoreLink",
                            f"Show every {title.lower()[:-1]} found.",
                        )
                        more.clicked.connect(partial(self.set_search_filter, key))
                        self.results_layout.addWidget(more, 0, Qt.AlignmentFlag.AlignLeft)
                    else:
                        note = label(
                            f"The first {limit:,} of {len(results):,}: add a word to narrow them.",
                            "helpCaption",
                        )
                        self.results_layout.addWidget(note)
            self.results_layout.addStretch(1)
        finally:
            self.search_results.setUpdatesEnabled(True)
        self.set_current_result(0)

    def _result_row(
        self,
        result: HelpSearchResult,
        terms: tuple[str, ...],
        mark: str,
        settings: UserSettings,
    ) -> ResultRow:
        if result.kind == "key":
            hint = KeyHint(KeyHintSpec(result.keys, result.title))
            row = ResultRow(result.title, result.detail, "Key", terms=terms, mark=mark, caps=hint)
        elif result.kind == "setting" and result.setting is not None:
            reference = result.setting
            now = value_words(reference, current_value(settings, reference))
            row = ResultRow(
                result.title,
                f"{result.detail} Now: {now}",
                "Setting",
                terms=terms,
                mark=mark,
                icon_name=_group_icon(reference),
            )
        else:
            topic = help_topic(result.topic_id)
            kind = (
                "Page"
                if is_workspace_topic(topic.topic_id)
                else "Tool"
                if topic.topic_id.startswith("tool-")
                else "Topic"
            )
            row = ResultRow(
                result.title, result.detail, kind, terms=terms, mark=mark, icon_name=topic.icon_name
            )
        index = len(self._rows)
        row.clicked.connect(partial(self._open_row, index))
        row.installEventFilter(self)
        self._rows.append(row)
        self._row_results.append(result)
        return row

    def _search_key(self, event: QKeyEvent) -> bool:
        """Up and Down in the search box move through the results."""

        if not self._rows or event.modifiers() not in (
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.KeypadModifier,
        ):
            return False
        key = event.key()
        if key == Qt.Key.Key_Down:
            self.set_current_result(self._current_row + 1)
        elif key == Qt.Key.Key_Up:
            self.set_current_result(self._current_row - 1)
        elif key == Qt.Key.Key_PageDown:
            self.set_current_result(self._current_row + 5)
        elif key == Qt.Key.Key_PageUp:
            self.set_current_result(self._current_row - 5)
        else:
            return False
        return True

    def _clear_search(self) -> None:
        if self.search_box.text():
            self.search_box.blockSignals(True)
            self.search_box.clear()
            self.search_box.blockSignals(False)
            self._search_text_changed("")

    def _open_current_result(self) -> None:
        if self.current_result is not None:
            self._open_row(self._current_row)

    def _open_row(self, index: int, *_args: object) -> None:
        if not 0 <= index < len(self._row_results):
            return
        result = self._row_results[index]
        if result.setting is not None:
            self.show_setting((result.setting,))
        else:
            self.show_topic(result.topic_id)
        self._focus_page_control()

    def shutdown(self) -> None:
        """Let the search's thread end (a panel closed with its window)."""

        self._search_timer.stop()
        self._search_runner.discard()


def _fold_text(text: str) -> QWidget:
    return label(text, "helpBody", rich_text=True, selectable=True)


def _group_icon(reference: SettingReference) -> str:
    from beatneat.ui.settings_layout import GROUPS_BY_KEY

    try:
        return GROUPS_BY_KEY[reference.group].icon
    except (KeyError, ValueError):
        return "settings"


__all__ = [
    "MAX_WIDTH",
    "MIN_WIDTH",
    "PANEL_WIDTH",
    "HelpLink",
    "HelpPanel",
    "KeyHint",
    "full_guide_target",
]
