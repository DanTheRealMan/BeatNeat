"""The graphical setup screens, using BeatNeat's Daylight and Midnight tokens."""

from __future__ import annotations

from pathlib import Path
from string import Template

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from beatneat.installer import ai_app_texts
from beatneat.installer.flows import install_summary_rows
from beatneat.installer.options import FILE_UNDO_NOTE, AnswersError, ToolChoice
from beatneat.installer.options import SERVER_DETAIL as SERVER_DETAIL
from beatneat.installer.plex_discovery import DiscoveredPlex, discover_plex
from beatneat.installer.programs import (
    DOWNLOAD_PAGES,
    no_archive_message,
    program_archive,
    route_choices,
    route_text,
)
from beatneat.installer.setup_labels import addon_title, tool_title
from beatneat.installer.setup_wizard import (
    NEVER_TOUCHED,
    SETUP_STEPS,
    STEP_LABELS,
    InstallDraft,
    InstallSelection,
    program_choices,
    program_links,
)
from beatneat.installer.tools import SPEECH_MODELS, TOOLS, ToolSpec
from beatneat.optional_addons import (
    ADDONS,
    ESSENTIA_LICENSE,
    ESSENTIA_MODEL_PAGE,
    ESSENTIA_NOTICE,
)
from beatneat.ui import review_messages as words
from beatneat.ui.ai_apps_panel import AiAppsFound, AiAppsPanel
from beatneat.ui.brand import Wordmark
from beatneat.ui.theme import THEME_TOKENS, resolve_theme, stylesheet_for_theme

_ASSETS = Path(__file__).resolve().parents[1] / "assets"
_SETUP_STYLE = Template(
    """
    QWidget#setupWindow, QWidget#setupPage { background: $bg; }
    QFrame#setupBar, QFrame#setupFooter, QFrame#setupCard {
        background: $surface; border: 1px solid $line;
    }
    QFrame#setupCard { border-radius: $panel_radius; }
    QFrame#setupNav { background: $surface; border-right: 1px solid $line; }
    QLabel#setupMuted { color: $muted; }
    QLabel#setupReady { color: $ok; }
    QLabel#setupProblem { color: $danger; }
    QLabel#setupStepActive {
        color: $accent; background: $accent_bg; padding: 6px 8px;
        border-radius: $control_radius; font-weight: 600;
    }
    QLabel#setupStep {
        color: $text2; padding: 6px 8px; font-weight: 600;
    }
    QLabel#setupStepDone {
        color: $ok; padding: 6px 8px; font-weight: 600;
    }
    QPushButton[setupPrimary="true"] {
        background: $accent; color: $accent_ink; border: 1px solid $accent;
    }
    QPushButton[setupWrite="true"] {
        background: $write_danger; color: $write_danger_text; border: 1px solid $write_danger;
    }
    QPushButton[setupPrimary="true"]:focus, QPushButton[setupWrite="true"]:focus {
        border: 2px solid $line_strong;
    }
    QPushButton[setupPrimary="true"]:disabled, QPushButton[setupWrite="true"]:disabled {
        background: $raised; color: $muted; border: 1px solid $line;
    }
    """
)


def apply_setup_theme(app: QApplication, theme: str | None = None) -> None:
    from PySide6.QtGui import QFontDatabase

    dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    name = theme or resolve_theme("system", windows_dark=dark)
    for path in (_ASSETS / "fonts").glob("*.ttf"):
        QFontDatabase.addApplicationFontFromData(path.read_bytes())
    app.setStyleSheet(stylesheet_for_theme(name) + _SETUP_STYLE.substitute(THEME_TOKENS[name]))


def label(text: str, *, style: str | None = None, name: str = "") -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    if style:
        widget.setProperty("typeStyle", style)
    if name:
        widget.setObjectName(name)
    return widget


def button(text: str, *, name: str = "") -> QPushButton:
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.setMinimumHeight(32)
    return widget


def surface(name: str = "setupCard", margins: int = 12) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName(name)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(margins, margins, margins, margins)
    layout.setSpacing(6)
    return frame, layout


def title_bar(version: str) -> tuple[QFrame, QHBoxLayout]:
    bar = QFrame()
    bar.setObjectName("setupBar")
    row = QHBoxLayout(bar)
    row.setContentsMargins(16, 6, 16, 6)
    row.addWidget(Wordmark(height=28, with_icon=True))
    row.addWidget(label(words.INSTALLER_SETUP(), style="heading"))
    row.addWidget(label(version, name="setupMuted"))
    row.addStretch()
    return bar, row


def scroll_page() -> tuple[QScrollArea, QVBoxLayout]:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    page = QWidget()
    page.setObjectName("setupPage")
    layout = QVBoxLayout(page)
    layout.setContentsMargins(24, 8, 24, 20)
    layout.setSpacing(12)
    scroll.setWidget(page)
    return scroll, layout


_AI_APPS = SETUP_STEPS.index("AI apps")


class _ReviewThread(QThread):
    prepared = Signal(object, str)

    def __init__(self, draft: InstallDraft) -> None:
        super().__init__()
        self._draft = draft

    def run(self) -> None:
        try:
            selected = self._draft.review()
        except (AnswersError, OSError, RuntimeError) as exc:
            self.prepared.emit(None, str(exc))
        else:
            self.prepared.emit(selected, "")


class _PlexThread(QThread):
    found = Signal(object)

    def __init__(self, draft: InstallDraft) -> None:
        super().__init__()
        self._draft = draft

    def run(self) -> None:
        self.found.emit(discover_plex(self._draft.env))


class InstallWizard(QDialog):
    """Five reviewed screens. Only Install releases an exact plan to the worker."""

    def __init__(self, draft: InstallDraft, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("setupWindow")
        self.setWindowTitle(words.INSTALLER_TITLE())
        self.setAccessibleName(words.INSTALLER_TITLE())
        self.setMinimumSize(680, 480)
        self.resize(960, 640)
        self._draft = draft
        self._review_thread: _ReviewThread | None = None
        self._plex_thread: _PlexThread | None = None
        self._reviewed: InstallSelection | None = None
        self.selection: InstallSelection | None = None
        self._folders: dict[str, QCheckBox] = {}
        self._programs: dict[str, QComboBox] = {}
        self._program_details: dict[str, QLabel] = {}
        self._paths = {
            name: choice.path for name, choice in draft.options.tools.items() if choice.path
        }
        self._extras: dict[str, QCheckBox] = {}
        self._addons: dict[str, QCheckBox] = {}

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        bar, title = title_bar(draft.prepared.version)
        facts = [
            row.detail
            for row in draft.detected.rows
            if row.title in {"Operating system", "Free disk space"}
        ]
        for fact in facts:
            title.addWidget(label(fact, name="setupReady"))
        column.addWidget(bar)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        navigation = QFrame()
        navigation.setObjectName("setupNav")
        navigation.setAccessibleName(words.INSTALLER_STEPS())
        navigation.setMinimumWidth(162)
        navigation.setMaximumWidth(220)
        stages = QVBoxLayout(navigation)
        stages.setContentsMargins(16, 24, 16, 20)
        stages.setSpacing(7)
        self._stages = tuple(label("") for _ in SETUP_STEPS)
        for stage in self._stages:
            stages.addWidget(stage)
        stages.addStretch()
        self._stage_note = label(NEVER_TOUCHED, name="setupMuted")
        stages.addWidget(self._stage_note)
        body.addWidget(navigation, 2)

        self._pages = QStackedWidget()
        self._music_page()
        self._program_page()
        self._extras_page()
        self._ai_apps_page()
        self._review_page()
        body.addWidget(self._pages, 7)
        column.addLayout(body, 1)
        footer = QFrame()
        footer.setObjectName("setupFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24, 12, 24, 12)
        self._cancel = button(words.CANCEL())
        self._back = button(words.SETUP_BACK())
        self._next = button("", name="setupNext")
        self._next.setAutoDefault(False)
        self._next.clicked.connect(self._advance)
        self._back.clicked.connect(self._previous)
        self._cancel.clicked.connect(self.reject)
        actions.addWidget(self._cancel)
        actions.addStretch()
        actions.addWidget(self._back)
        actions.addWidget(self._next)
        column.addWidget(footer)
        self._go(0)

    def _page(self, title: str, description: str | QLabel) -> QVBoxLayout:
        scroll, column = scroll_page()
        self._pages.addWidget(scroll)
        column.addWidget(label(title, style="title"))
        column.addWidget(
            description
            if isinstance(description, QLabel)
            else label(description, name="setupMuted")
        )
        return column

    def _music_page(self) -> None:
        column = self._page(
            "Where is your music?", "Choose the folders BeatNeat should look after."
        )
        folders, self._folder_list = surface()
        for path in self._draft.music_candidates():
            self._add_folder(path, checked=path in self._draft.options.library_folders)
        add = button("Add another folder…")
        add.clicked.connect(self._browse_music)
        self._folder_list.addWidget(add, alignment=Qt.AlignmentFlag.AlignLeft)
        column.addWidget(folders)
        recovery, group = surface()
        group.addWidget(label(words.HOME_RECOVERY(), style="heading"))
        group.addWidget(
            label(
                f"BeatNeat keeps removed songs here. {FILE_UNDO_NOTE} "
                "Choose a location outside your music folders."
            )
        )
        row = QHBoxLayout()
        self._recovery = QLineEdit(self._draft.options.recovery_folder or "")
        self._recovery.setAccessibleName("Recovery folder path")
        self._recovery.setPlaceholderText("Choose this later in Settings")
        row.addWidget(self._recovery, 1)
        change = button(words.COVERS_WRITE_CHANGE())
        change.setAccessibleName("Choose a recovery folder")
        change.clicked.connect(self._browse_recovery)
        row.addWidget(change)
        group.addLayout(row)
        column.addWidget(recovery)
        column.addStretch()

    def _add_folder(self, path: str, *, checked: bool) -> None:
        if path in self._folders:
            self._folders[path].setChecked(checked)
            return
        item = QCheckBox(path.replace("&", "&&"))
        item.setAccessibleName(path)
        item.setMinimumHeight(30)
        item.setChecked(checked)
        self._folder_list.insertWidget(len(self._folders), item)
        self._folders[path] = item

    def _browse_music(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Add a music folder")
        if path:
            self._add_folder(path, checked=True)

    def _browse_recovery(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose a recovery folder")
        if path:
            self._recovery.setText(path)

    def _program_page(self) -> None:
        column = self._page(
            "Programs BeatNeat uses",
            "Setup installs the programs you choose when you confirm Install.",
        )
        route_box, route_layout = surface(margins=8)
        self._route = QComboBox()
        self._route.setAccessibleName(words.INSTALLER_ROUTE())
        for key, title, detail in route_choices():
            self._route.addItem(title, key)
            self._route.setItemData(self._route.count() - 1, detail, Qt.ItemDataRole.ToolTipRole)
        self._route.setCurrentIndex(self._route.findData(self._draft.options.program_route))
        route = QHBoxLayout()
        route.addWidget(label(words.INSTALLER_ROUTE(), style="heading"))
        route.addStretch()
        route.addWidget(self._route)
        route_layout.addLayout(route)
        self._route_detail = label(words.INSTALLER_ROUTE_INFO(), name="setupMuted")
        route_layout.addWidget(self._route_detail)
        column.addWidget(route_box)
        column.addWidget(label("Needed", style="heading"))
        for tool in TOOLS:
            self._program_row(column, tool)
        column.addWidget(label("Optional", style="heading"))
        optional = QGridLayout()
        optional.setSpacing(8)
        for index, (title, detail, url) in enumerate(program_links()):
            frame, row = surface(margins=8)
            heading = QHBoxLayout()
            heading.addWidget(label(title, style="heading"), 1)
            link = button("Guide" if title == "MusicBrainz mirror" else "Download page")
            link.setAccessibleName(f"{title} download or setup page")
            link.clicked.connect(lambda _checked=False, target=url: self._open_link(target))
            heading.addWidget(link)
            row.addLayout(heading)
            row.addWidget(label(detail, name="setupMuted"))
            optional.addWidget(frame, index // 2, index % 2)
        column.addLayout(optional)
        column.addStretch()
        self._route.currentIndexChanged.connect(self._route_changed)
        self._route_changed()

    def _program_row(self, column: QVBoxLayout, tool: ToolSpec) -> None:
        frame, body = surface(margins=8)
        heading = QHBoxLayout()
        title = tool_title(tool.name)
        heading.addWidget(label(title, style="heading"), 1)
        box = QComboBox()
        box.setAccessibleName(words.INSTALLER_INSTALL_CHOICE(tool=title))
        box.setMinimumWidth(190)
        heading.addWidget(box)
        link = button("Download page")
        link.setAccessibleName(words.INSTALLER_DOWNLOAD_PAGE(tool=title))
        link.clicked.connect(lambda _checked=False: self._open_link(DOWNLOAD_PAGES[tool.name]))
        heading.addWidget(link)
        body.addLayout(heading)
        status = self._draft.detected.tools.get(tool.name)
        available = (
            "Audio fingerprinting · requires version 1.6.2 or newer."
            if tool.name == "fpcalc"
            else "Audio conversion and quality checks · requires ffprobe."
        )
        if status is not None and status.usable:
            available = f"Found {status.version} at {status.path}"
        elif status is not None and status.problem:
            available = status.problem
        body.addWidget(label(available, name="setupMuted"))
        detail = label("", name="setupMuted")
        body.addWidget(detail)
        self._programs[tool.name] = box
        self._program_details[tool.name] = detail
        box.currentIndexChanged.connect(lambda _index, selected=tool: self._tool_changed(selected))
        column.addWidget(frame)

    def _open_link(self, url: str) -> None:
        if self._draft.env.sandbox is None:
            QDesktopServices.openUrl(QUrl(url))

    def _route_changed(self) -> None:
        route = str(self._route.currentData())
        self._draft.options.program_route = route
        self._route_detail.setText(route_text(route)[1])
        for tool in TOOLS:
            box = self._programs[tool.name]
            box.blockSignals(True)
            choices, default = program_choices(tool, self._draft)
            box.clear()
            for action, title, detail in choices:
                box.addItem(title, action)
                box.setItemData(box.count() - 1, detail, Qt.ItemDataRole.ToolTipRole)
            box.setCurrentIndex(box.findData(default))
            box.blockSignals(False)
            self._update_program_detail(tool)

    def _update_program_detail(self, tool: ToolSpec) -> None:
        box = self._programs[tool.name]
        action = box.currentData()
        detail = (
            "" if action == "use_found" else str(box.currentData(Qt.ItemDataRole.ToolTipRole) or "")
        )
        if action == "path":
            detail = self._paths.get(tool.name, detail)
        if action == "archive" and tool.name == "ffmpeg":
            detail += " · Third-party build linked from ffmpeg.org"
        detected = self._draft.detected
        if tool.name == "ffmpeg" and not program_archive(
            tool.name, detected.platform, detected.machine
        ):
            detail += " " + no_archive_message(detected.platform)
        self._program_details[tool.name].setText(detail.strip())
        self._program_details[tool.name].setVisible(bool(detail.strip()))

    def _tool_changed(self, tool: ToolSpec) -> None:
        box = self._programs[tool.name]
        if box.currentData() == "path":
            path, _ = QFileDialog.getOpenFileName(
                self,
                words.INSTALLER_CHOOSE_TOOL(tool=tool_title(tool.name)),
                self._paths.get(tool.name, ""),
            )
            if path:
                self._paths[tool.name] = path
            elif tool.name not in self._paths:
                box.setCurrentIndex(box.findData("skip"))
        self._update_program_detail(tool)

    def _check(
        self, body: QVBoxLayout, key: str, title: str, description: str, *, enabled: bool
    ) -> QCheckBox:
        checkbox = QCheckBox(title)
        checkbox.setObjectName(f"setup-{key}")
        checkbox.setMinimumHeight(24)
        checkbox.setChecked(enabled)
        if description:
            checkbox.setToolTip(description)
        body.addWidget(checkbox)
        return checkbox

    def _extras_page(self) -> None:
        column = self._page(
            "Anything extra?", "You can change the optional add-ons later in Manage."
        )
        options = self._draft.options
        cards = QHBoxLayout()
        first, left = surface()
        second, right = surface()
        cards.addWidget(first, 1, Qt.AlignmentFlag.AlignTop)
        cards.addWidget(second, 1)
        server_detail = words.INSTALLER_SERVER_DETAIL()
        for key, title, detail in (
            (
                "desktop",
                words.INSTALLER_DESKTOP(),
                "Open the workbench to scan, review and apply changes.",
            ),
            (
                "start_menu_shortcut",
                words.INSTALLER_SHORTCUT(),
                "Add BeatNeat to your application menu.",
            ),
            (
                "desktop_shortcut",
                words.INSTALLER_DESKTOP_SHORTCUT(),
                "Add an icon to your desktop.",
            ),
            (
                "cli",
                words.INSTALLER_CLI(),
                "For scripts and other programs.",
            ),
            ("add_to_path", words.INSTALLER_ADD_COMMAND(), "Use beatneat from a new terminal."),
            ("use_server", words.INSTALLER_SERVER_USE(), server_detail),
        ):
            self._extras[key] = self._check(
                left, key, title, detail, enabled=bool(getattr(options, key))
            )
        use = self._extras["use_server"]
        use.setAccessibleDescription(server_detail)
        sign_in = QVBoxLayout()
        sign_in.setContentsMargins(24, 0, 0, 0)
        sign_in.setSpacing(6)
        sign_in.addWidget(label(server_detail, name="setupMuted"))
        left.addLayout(sign_in)
        for key, title, checked in (
            (
                "show_icon_at_sign_in",
                words.INSTALLER_SHOW_ICON(),
                not options.use_server or options.show_icon_at_sign_in,
            ),
            (
                "start_server_at_sign_in",
                words.INSTALLER_START_SERVER(),
                options.start_server_at_sign_in,
            ),
        ):
            child = self._check(sign_in, key, title, "", enabled=checked)
            self._extras[key] = child
            child.setVisible(use.isChecked())
            use.toggled.connect(child.setVisible)
        for addon in ADDONS:
            self._addons[addon.key] = self._check(
                right,
                addon.key,
                addon_title(addon.key),
                addon.setup_text,
                enabled=addon.key in options.extras(),
            )
            right.addWidget(
                label(f"{addon.purpose} About {addon.download} to download.", name="setupMuted")
            )
        right.addWidget(label(ESSENTIA_NOTICE, name="setupMuted"))
        links = QHBoxLayout()
        for title, target in (
            ("Essentia model page", ESSENTIA_MODEL_PAGE),
            ("Essentia licence", ESSENTIA_LICENSE),
        ):
            link = button(title)
            link.clicked.connect(lambda _checked=False, url=target: self._open_link(url))
            links.addWidget(link)
        right.addLayout(links)
        self._model = QComboBox()
        self._model.setAccessibleName(words.INSTALLER_SPEECH_MODEL())
        for name, size in SPEECH_MODELS.items():
            self._model.addItem(f"{name} · {size}", name)
        self._model.setCurrentIndex(self._model.findData(options.speech_model))
        right.addWidget(self._model)
        self._download_model = QCheckBox("Download the speech model now")
        self._download_model.setChecked(options.speech_model_download)
        right.addWidget(self._download_model)
        self._model.setEnabled(self._addons["speech"].isChecked())
        self._download_model.setEnabled(self._addons["speech"].isChecked())
        self._addons["speech"].toggled.connect(self._model.setEnabled)
        self._addons["speech"].toggled.connect(self._download_model.setEnabled)
        column.addLayout(cards)
        accounts, body = surface()
        self._extras["online_lookups"] = self._check(
            body,
            "online_lookups",
            "Online lookups",
            "Uses fingerprints and short searches. Audio and paths stay on this computer.",
            enabled=options.online_lookups,
        )
        body.addWidget(
            label(
                "Uses fingerprints and short searches. Audio and paths stay on this computer.",
                name="setupMuted",
            )
        )
        self._plex = self._address(body, words.SETUP_PLEX_ADDRESS(), options.plex_server_url)
        plex_row = QHBoxLayout()
        self._find_plex = button(words.INSTALLER_FIND())
        self._find_plex.setAccessibleName(words.INSTALLER_FIND_PLEX())
        self._find_plex.clicked.connect(self._discover_plex)
        self._find_plex.setEnabled(not self._draft.env.offline)
        plex_row.addWidget(self._find_plex)
        self._plex_status = label("", name="setupMuted")
        plex_row.addWidget(self._plex_status, 1)
        body.addLayout(plex_row)
        self._mirror = self._address(
            body, "MusicBrainz mirror address", options.musicbrainz_mirror_url
        )
        column.addWidget(accounts)
        column.addStretch()

    def _ai_apps_page(self) -> None:
        detected = self._draft.detected
        self._ai_apps_intro = label("", name="setupMuted")
        column = self._page(ai_app_texts.TITLE, self._ai_apps_intro)
        access, apps = detected.ai_app_access, self._draft.system.ai_apps
        self.ai_apps = AiAppsPanel(
            lambda: AiAppsFound.check(apps(), access),
            AiAppsFound(detected.ai_apps, access, detected.earlier_commands),
            apps=apps,
        )
        self.ai_apps.changed.connect(self._ai_apps_changed)
        column.addWidget(self.ai_apps)
        column.addStretch()
        self._show_ai_apps_intro()

    def _show_ai_apps_intro(self) -> None:
        found = bool(self.ai_apps.states())
        self._ai_apps_intro.setText(ai_app_texts.INTRO if found else ai_app_texts.INTRO_NONE)

    def _ai_apps_changed(self) -> None:
        self._show_ai_apps_intro()
        self._label_next()

    def _label_next(self) -> None:
        """One button goes on from every page; it says when a page is left as it is."""

        index = self._pages.currentIndex()
        if index == _AI_APPS:
            panel = self.ai_apps
            skips = bool(panel.states()) and not panel.chosen() and not panel.disconnects()
            text = words.SETUP_SKIP() if skips else words.INSTALLER_NEXT_REVIEW()
        else:
            skips = False
            text = (
                words.INSTALLER_INSTALL()
                if index == len(SETUP_STEPS) - 1
                else words.INSTALLER_NEXT(step=STEP_LABELS[index + 1]())
            )
        review = index == len(SETUP_STEPS) - 1
        self._next.setText(text)
        self._next.setProperty("setupPrimary", not review and not skips)
        self._next.setProperty("setupWrite", review)
        self._next.style().unpolish(self._next)
        self._next.style().polish(self._next)

    def _address(self, body: QVBoxLayout, name: str, value: str | None) -> QLineEdit:
        field = QLineEdit(value or "")
        field.setAccessibleName(name)
        field.setMinimumHeight(30)
        body.addWidget(label(name))
        body.addWidget(field)
        return field

    def _discover_plex(self) -> None:
        if self._plex_thread is not None:
            return
        self._find_plex.setEnabled(False)
        self._next.setEnabled(False)
        self._back.setEnabled(False)
        self._cancel.setEnabled(False)
        self._plex_status.setText("Looking for a local Plex server…")
        self._plex_thread = _PlexThread(self._draft)
        self._plex_thread.found.connect(self._choose_plex)
        self._plex_thread.finished.connect(self._plex_finished)
        self._plex_thread.start()

    def _choose_plex(self, servers: tuple[DiscoveredPlex, ...]) -> None:
        if not servers:
            self._plex_status.setText("No Plex server answered. You can enter an address.")
            return
        choices = [f"{server.name} · {server.address}" for server in servers]
        selected, accepted = QInputDialog.getItem(
            self, "Plex Media Server", "Choose a server", choices, 0, False
        )
        self._plex_status.setText("Plex Media Server found on your network.")
        if accepted:
            self._plex.setText(servers[choices.index(selected)].address)

    def _plex_finished(self) -> None:
        if self._plex_thread is not None:
            self._plex_thread.deleteLater()
        self._plex_thread = None
        self._find_plex.setEnabled(True)
        self._back.setEnabled(True)
        self._next.setEnabled(True)
        self._cancel.setEnabled(True)

    def _review_page(self) -> None:
        column = self._page("Ready to install", "Install writes only the items in this review.")
        report, body = surface()
        folder = QHBoxLayout()
        folder.addWidget(label("Program folder", style="heading"))
        self._program_folder = label(str(self._draft.layout.root))
        folder.addWidget(self._program_folder, 1)
        self._change_program_folder = button(words.COVERS_WRITE_CHANGE())
        self._change_program_folder.setAccessibleName("Choose the program folder")
        self._change_program_folder.clicked.connect(self._browse_program_folder)
        folder.addWidget(self._change_program_folder)
        body.addLayout(folder)
        self._review_text = label("")
        self._review_text.setAccessibleName("Reviewed installation changes")
        body.addWidget(self._review_text)
        column.addWidget(report)
        self._review_error = label("", name="setupProblem")
        column.addWidget(self._review_error)
        column.addWidget(label(NEVER_TOUCHED, name="setupReady"))
        column.addStretch()

    def _browse_program_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose an empty program folder")
        if path:
            self._draft.program_root = Path(path)
            self._program_folder.setText(path)
            self._prepare_review()

    def _go(self, index: int) -> None:
        self._pages.setCurrentIndex(index)
        self._back.setEnabled(index > 0)
        for position, stage in enumerate(self._stages):
            previous = position < index
            stage.setText(f"{'✓' if previous else position + 1}  {STEP_LABELS[position]()}")
            stage.setObjectName(
                "setupStepActive"
                if position == index
                else "setupStepDone"
                if previous
                else "setupStep"
            )
            stage.setAccessibleDescription(
                "Current step" if position == index else "Complete" if previous else ""
            )
            stage.style().unpolish(stage)
            stage.style().polish(stage)
        review = index == len(SETUP_STEPS) - 1
        self._stage_note.setText(
            "Install writes only the items in this review." if review else NEVER_TOUCHED
        )
        self._label_next()
        self._next.setEnabled(not review)
        if review:
            self._prepare_review()

    def _previous(self) -> None:
        self._go(max(0, self._pages.currentIndex() - 1))

    def _advance(self) -> None:
        index = self._pages.currentIndex()
        if index == len(SETUP_STEPS) - 1:
            if self._reviewed is not None:
                self.selection = self._reviewed
                self.accept()
            return
        self._go(index + 1)

    def _prepare_review(self) -> None:
        if self._review_thread is not None:
            return
        options = self._draft.options
        options.library_folders = [path for path, box in self._folders.items() if box.isChecked()]
        options.recovery_folder = self._recovery.text().strip() or None
        options.tools = {
            name: ToolChoice(str(box.currentData()), self._paths.get(name))
            for name, box in self._programs.items()
        }
        for key, checkbox in self._extras.items():
            setattr(options, key, checkbox.isChecked())
        options.set_sign_in(
            icon=options.show_icon_at_sign_in, server=options.start_server_at_sign_in
        )
        options.set_extras(
            [name for name, checkbox in self._addons.items() if checkbox.isChecked()]
        )
        # A new look may have found other apps than the first one did.
        self.ai_apps.wait_for_look()
        self._draft.detected.ai_apps = self.ai_apps.states()
        options.ai_apps = self.ai_apps.chosen()
        options.ai_apps_may_apply = self.ai_apps.may_apply()
        options.speech_model = str(self._model.currentData())
        options.speech_model_download = options.speech and self._download_model.isChecked()
        options.plex_server_url = self._plex.text().strip() or None
        options.musicbrainz_mirror_url = self._mirror.text().strip() or None
        self._reviewed = None
        self._review_error.clear()
        self._review_text.setText("Checking your choices…")
        self._next.setEnabled(False)
        self._back.setEnabled(False)
        self._cancel.setEnabled(False)
        self._change_program_folder.setEnabled(False)
        self._review_thread = _ReviewThread(self._draft)
        self._review_thread.prepared.connect(self._review_prepared)
        self._review_thread.finished.connect(self._review_finished)
        self._review_thread.start()

    def _review_prepared(self, selected: InstallSelection | None, error: str) -> None:
        self._reviewed = selected
        if selected is None:
            self._review_text.clear()
            self._review_error.setText(error)
            return
        rows = install_summary_rows(
            selected.plan,
            selected.options,
            selected.secrets,
            self._draft.prepared.version,
            detected=self._draft.detected,
        )
        self._review_text.setText("\n".join(rows))

    def _review_finished(self) -> None:
        if self._review_thread is not None:
            self._review_thread.deleteLater()
        self._review_thread = None
        self._next.setEnabled(self._reviewed is not None)
        self._back.setEnabled(True)
        self._cancel.setEnabled(True)
        self._change_program_folder.setEnabled(True)

    def reject(self) -> None:
        if self._review_thread is None and self._plex_thread is None:
            self.ai_apps.wait_for_look()
            super().reject()
