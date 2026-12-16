"""The guided first-run setup (0.8.4; it replaced the setup checklist).

Six steps, none of them needing a command line: welcome; the music folders; identification
(Chromaprint's fpcalc, online lookups, AcoustID and its key, MusicBrainz); Plex (optional); the
Assistant (optional, 0.8.67, ui/first_run_assistant.py); and a summary that saves the choices and
offers the tour. Every step is optional and explained.

Setup never changes a music file. Finishing saves the settings (the same validated path as
Settings), stores a key or token in Windows Credential Manager and remembers the folders; a scan
starts only when the summary's "Scan the music folders now" is chosen, and scanning only reads.
Connecting an account saves online permission and any typed application key immediately.

The setup opens by itself once, at the first start of a new library (``ui/app.py``): also after
the installer has made the database, with the installer's answers filled in (0.8.67). Help > Set up
BeatNeat and Settings > Library > Open setup guide open it later.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

import shiboken6
from pydantic import ValidationError
from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.assistant_setup import (
    AssistantKeyStore,
    Consent,
    effective_privacy,
)
from beatneat.application.assistant_trial import AssistantChoice, choice_updates
from beatneat.config import UserSettings
from beatneat.domain.assistant import AssistantPrivacy, provider_label
from beatneat.providers.acoustid_keys import (
    ACOUSTID_APPLICATION_KEY_LABEL,
    ACOUSTID_APPLICATION_KEY_LINK,
    ACOUSTID_APPLICATION_KEY_URL,
    packaged_application_key_state,
)
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.first_run_assistant import AssistantStep, AssistantStepCallbacks
from beatneat.ui.first_run_text import guide_label as _label
from beatneat.ui.first_run_text import set_tone as _set_tone
from beatneat.ui.removal_recovery import (
    RecoveryLocationChoice,
    choose_recovery_location,
    recovery_folder_outside_library,
    recovery_limit_text,
)

ACOUSTID_REFERENCE = "keyring:mp3-cleaner/acoustid"
PLEX_REFERENCE = "keyring:mp3-cleaner/plex"
CHROMAPRINT_URL = "https://acoustid.org/chromaprint"
ACOUSTID_KEY_URL = ACOUSTID_APPLICATION_KEY_URL

STEP_TITLES: tuple[str, ...] = (
    "Welcome",
    "Music folders",
    "Identification",
    "Plex",
    "Assistant",
    "Summary",
)
IDENTIFICATION_STEP = STEP_TITLES.index("Identification")
PLEX_STEP = STEP_TITLES.index("Plex")
ASSISTANT_STEP = STEP_TITLES.index("Assistant")


@dataclass(frozen=True, slots=True)
class FirstRunEnvironment:
    """What setup starts from, read when it opens."""

    roots: tuple[Path, ...]
    default_recursive: bool
    default_location: str
    fingerprint_executable: str
    fpcalc_available: bool
    fpcalc_detail: str
    online_lookup_enabled: bool
    acoustid_enabled: bool
    musicbrainz_enabled: bool
    acoustid_key_stored: bool
    plex_enabled: bool
    plex_server_url: str
    plex_token_stored: bool
    recovery_folder: str | None = None
    recovery_rule: str = ""
    use_recycle_bin: bool = False
    # 0.8.67: who answers now, when the Assistant is ready, and what it may send.
    assistant_now: str = ""
    assistant_sends: AssistantPrivacy = "tags"
    built_in: bool = False
    fresh: bool = False
    account_connected: bool = False
    data_dir: Path | None = None

    @classmethod
    def from_settings(
        cls,
        settings: UserSettings,
        *,
        roots: Iterable[Path],
        fpcalc: tuple[bool, str],
        assistant_ready: bool = False,
        fresh: bool = False,
        account_connected: bool = False,
        data_dir: Path | None = None,
    ) -> FirstRunEnvironment:
        return cls(
            roots=tuple(roots),
            default_recursive=settings.default_recursive,
            default_location=settings.default_library_location or "",
            fingerprint_executable=settings.fingerprint_executable,
            fpcalc_available=fpcalc[0],
            fpcalc_detail=fpcalc[1],
            online_lookup_enabled=settings.online_lookup_enabled,
            acoustid_enabled=settings.acoustid_enabled,
            musicbrainz_enabled=settings.musicbrainz_enabled,
            acoustid_key_stored=bool(settings.acoustid_credential_ref),
            built_in=not settings.acoustid_credential_ref
            and packaged_application_key_state() == "built_in",
            fresh=fresh,
            account_connected=account_connected,
            data_dir=data_dir,
            plex_enabled=settings.plex_enabled,
            plex_server_url=settings.plex_server_url,
            plex_token_stored=bool(settings.plex_credential_ref),
            recovery_folder=settings.backup_directory,
            recovery_rule=recovery_limit_text(settings),
            use_recycle_bin=settings.local_removal_destination == "windows_recycle_bin",
            assistant_now=provider_label(settings.assistant_provider) if assistant_ready else "",
            assistant_sends=effective_privacy(settings),
        )


@dataclass(frozen=True, slots=True)
class FirstRunPlan:
    """What the user chose; ``apply_first_run_plan`` saves it."""

    folders: tuple[Path, ...]
    recursive: bool
    fingerprint_executable: str
    online_lookup_enabled: bool
    acoustid_enabled: bool
    musicbrainz_enabled: bool
    plex_enabled: bool
    plex_server_url: str
    acoustid_key: str = field(default="", repr=False)
    plex_token: str = field(default="", repr=False)
    scan_now: bool = False
    start_tour: bool = False
    recovery: RecoveryLocationChoice | None = None
    # 0.8.67: who answers the Assistant; None leaves it as it is.
    assistant: AssistantChoice | None = None


@dataclass(frozen=True, slots=True)
class FirstRunResult:
    """What finishing saved; ``problems`` say what was not saved and why."""

    settings: UserSettings
    changed: tuple[str, ...] = ()
    folders_added: tuple[Path, ...] = ()
    problems: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return not self.problems


def _validation_message(exc: ValidationError) -> str:
    messages = []
    for error in exc.errors():
        message = str(error.get("msg", "")).removeprefix("Value error, ")
        messages.append(message)
    return " ".join(messages) or "A value is not valid."


def _persist(settings: UserSettings, persist: Callable[[UserSettings], bool]) -> bool:
    try:
        return persist(settings)
    except (OSError, RuntimeError, ValueError, SQLAlchemyError):
        return False


def _finish_assistant(
    choice: AssistantChoice,
    previous: UserSettings,
    saved: UserSettings,
    persist: Callable[[UserSettings], bool],
    keys: AssistantKeyStore,
    confirm: Callable[[Consent], bool | None],
) -> tuple[UserSettings, str]:
    """Complete an already saved choice or report exactly which parts survived."""

    if choice.key:
        try:
            keys.store(choice.provider, choice.key)
        except Exception:
            # Credential backends can include a secret in their exception text. Leave
            # unrelated settings alone when putting the earlier Assistant choice back.
            old = {name: getattr(previous, name) for name in choice_updates(choice)}
            problem = f"The {provider_label(choice.provider)} key was not stored. "
            try:
                restored = UserSettings.model_validate({**saved.model_dump(), **old})
            except ValidationError:
                restored = None
            if restored is not None and (saved == restored or _persist(restored, persist)):
                return (
                    restored,
                    problem + "The previous Assistant settings were restored. Try again.",
                )
            return saved, problem + (
                "The new Assistant settings were kept. Check the key in Settings > AI providers."
            )
    kept = (
        "The Assistant settings and key were kept."
        if choice.key
        else "The Assistant settings were kept. No key was changed."
    )
    try:
        confirmed = confirm(Consent(choice.provider, effective_privacy(saved)))
    except Exception:
        return saved, f"{kept} The privacy choice wasn't saved. Confirm it again in the Assistant."
    if confirmed is False:
        return saved, f"{kept} The privacy choice lasts only for this session. Try saving again."
    return saved, ""


def apply_first_run_plan(
    plan: FirstRunPlan,
    *,
    settings: UserSettings,
    persist: Callable[[UserSettings], bool],
    add_root: Callable[[Path, bool], None],
    store_secret: Callable[[str, str], None],
    assistant_keys: AssistantKeyStore,
    confirm_assistant: Callable[[Consent], bool | None],
) -> FirstRunResult:
    """Save the choices and folders without touching music. The Assistant's settings
    must be saved before replacing a key, and its key before confirming privacy."""

    problems: list[str] = []
    updates: dict[str, object] = {
        "fingerprint_executable": plan.fingerprint_executable.strip() or "fpcalc",
        "online_lookup_enabled": plan.online_lookup_enabled,
        "acoustid_enabled": plan.acoustid_enabled,
        "musicbrainz_enabled": plan.musicbrainz_enabled,
        "plex_enabled": plan.plex_enabled,
        "plex_server_url": plan.plex_server_url.strip() or settings.plex_server_url,
    }
    if plan.recovery is not None:
        if plan.recovery.folder is None:
            updates["local_removal_destination"] = "windows_recycle_bin"
        elif recovery_folder_outside_library(plan.recovery.folder, plan.folders):
            updates["local_removal_destination"] = "managed_recovery"
            updates["backup_directory"] = str(plan.recovery.folder)
        else:
            problems.append("Choose a recovery folder outside the Library.")
    for secret, field_name, default_reference, name in (
        (
            plan.acoustid_key,
            "acoustid_credential_ref",
            ACOUSTID_REFERENCE,
            f"The {ACOUSTID_APPLICATION_KEY_LABEL}",
        ),
        (plan.plex_token, "plex_credential_ref", PLEX_REFERENCE, "The Plex token"),
    ):
        if not secret.strip():
            continue
        current = getattr(settings, field_name)
        reference = current if isinstance(current, str) and current else default_reference
        try:
            store_secret(reference, secret.strip())
        except Exception:
            problems.append(f"{name} was not stored. Check the credential store and try again.")
        else:
            updates[field_name] = reference
    assistant = plan.assistant
    if assistant is not None:
        updates.update(choice_updates(assistant))
    saved_settings = settings
    # Even changing just the key must check this window can still write.
    if assistant is not None or any(getattr(settings, n) != v for n, v in updates.items()):
        try:
            candidate = UserSettings.model_validate({**settings.model_dump(), **updates})
        except ValidationError as exc:
            problems.append(f"Settings were not saved: {_validation_message(exc)}")
        else:
            if not _persist(candidate, persist):
                problems.append(
                    "Settings were not saved: this window cannot write to the database now."
                )
            else:
                saved_settings = candidate
                if assistant is not None:
                    saved_settings, problem = _finish_assistant(
                        assistant, settings, candidate, persist, assistant_keys, confirm_assistant
                    )
                    if problem:
                        problems.append(problem)
    changed = tuple(
        name for name in updates if getattr(settings, name) != getattr(saved_settings, name)
    )
    added: list[Path] = []
    for folder in plan.folders:
        try:
            add_root(folder, plan.recursive)
        # A refused root (read-only window, unreadable path) is reported, never fatal.
        except (OSError, ValueError, RuntimeError, SQLAlchemyError) as exc:
            problems.append(f"{folder} was not added: {exc}")
        else:
            added.append(folder)
    return FirstRunResult(
        settings=saved_settings,
        changed=changed,
        folders_added=tuple(added),
        problems=tuple(problems),
    )


def show_saved_values(root: QWidget, settings: UserSettings, fields: Iterable[str]) -> None:
    """Show saved values in their Settings controls (found by each setting's control name)."""

    for name in fields:
        reference = SETTINGS_BY_FIELD.get(name)
        if reference is None:
            continue
        control = root.findChild(QWidget, reference.control)
        value = getattr(settings, name)
        if isinstance(control, QCheckBox) and isinstance(value, bool):
            control.setChecked(value)
        elif isinstance(control, QComboBox) and (index := control.findData(value)) >= 0:
            control.setCurrentIndex(index)
        elif isinstance(control, QLineEdit):
            control.setText("" if value is None else str(value))


@dataclass(frozen=True, slots=True)
class FirstRunCallbacks:
    """What the dialog asks of the window."""

    apply: Callable[[FirstRunPlan], FirstRunResult]
    check_fpcalc: Callable[[str], tuple[bool, str]]
    choose_folder: Callable[[QWidget, str], Path | None]
    choose_fpcalc: Callable[[QWidget, str], str | None]
    open_url: Callable[[str], None]
    assistant: AssistantStepCallbacks
    connect_account: Callable[[FirstRunDialog], str] | None = None


def choose_folder_dialog(parent: QWidget, start: str) -> Path | None:
    selected = QFileDialog.getExistingDirectory(parent, "Choose a music folder", start)
    return Path(selected) if selected else None


def choose_fpcalc_dialog(parent: QWidget, start: str) -> str | None:
    selected, _filter = QFileDialog.getOpenFileName(
        parent, "Choose fpcalc", start, "fpcalc (fpcalc.exe fpcalc);;Programs (*.exe)"
    )
    return selected or None


def open_url(url: str) -> None:
    QDesktopServices.openUrl(QUrl(url))


class FirstRunDialog(QDialog):
    """The six-step setup; finishing saves the choices through ``callbacks.apply``."""

    # Only the follow-up actions leave the dialog, never the plan containing typed secrets.
    completed = Signal(bool, bool)

    def __init__(
        self,
        environment: FirstRunEnvironment,
        callbacks: FirstRunCallbacks,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("firstRunDialog")
        self.setWindowTitle("Set up BeatNeat")
        self.setAccessibleName("Set up BeatNeat")
        self.setModal(True)
        self.resize(820, 600)
        self._environment = environment
        self._callbacks = callbacks
        self._new_folders: list[Path] = []
        self._recovery_choice: RecoveryLocationChoice | None = None
        self._fpcalc_executable = environment.fingerprint_executable
        self._fpcalc_available = environment.fpcalc_available
        self._suggest_services = environment.fresh and not environment.online_lookup_enabled
        self._direct_summary = False
        self.result_of_finish: FirstRunResult | None = None

        outer = QHBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 16)
        outer.setSpacing(20)
        steps_frame = QFrame()
        steps_frame.setObjectName("firstRunSteps")
        steps_frame.setFixedWidth(200)
        steps_layout = QVBoxLayout(steps_frame)
        steps_layout.setContentsMargins(12, 16, 12, 16)
        steps_layout.setSpacing(4)
        steps_layout.addWidget(_label("SETUP", "firstRunStepsLabel", wrap=False))
        self.step_items: list[QLabel] = []
        for number, title in enumerate(STEP_TITLES, start=1):
            item = _label(f"{number}  {title}", "firstRunStepItem", wrap=False)
            self.step_items.append(item)
            steps_layout.addWidget(item)
        steps_layout.addStretch(1)
        outer.addWidget(steps_frame)

        column = QVBoxLayout()
        column.setSpacing(12)
        self.step_count = _label("", "firstRunStepCount", wrap=False)
        column.addWidget(self.step_count)
        self.pages = QStackedWidget()
        self.pages.setObjectName("firstRunPages")
        self.pages.addWidget(self._welcome_page())
        self.pages.addWidget(self._folders_page())
        self.pages.addWidget(self._identification_page())
        self.pages.addWidget(self._plex_page())
        self.pages.addWidget(self._assistant_page())
        self.pages.addWidget(self._summary_page())
        column.addWidget(self.pages, 1)

        actions = QHBoxLayout()
        self.close_button = QPushButton("Close")
        self.close_button.setObjectName("firstRunCloseButton")
        self.close_button.setProperty("kind", "quiet")
        self.close_button.setToolTip(
            "Close setup. Downloads and account connection choices are kept. "
            "Help > Set up BeatNeat opens it again."
        )
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.close_button)
        actions.addStretch(1)
        self.back_button = QPushButton("Back")
        self.back_button.setObjectName("firstRunBackButton")
        self.back_button.clicked.connect(self.go_back)
        actions.addWidget(self.back_button)
        self.next_button = QPushButton("Next")
        self.next_button.setObjectName("firstRunNextButton")
        self.next_button.setProperty("kind", "primary")
        self.next_button.setDefault(True)
        self.next_button.clicked.connect(self.go_next)
        actions.addWidget(self.next_button)
        self.summary_button = QPushButton("Review setup")
        self.summary_button.setObjectName("firstRunToSummaryButton")
        self.summary_button.setProperty("kind", "primary")
        self.summary_button.setToolTip("Go straight to the summary and choose whether to scan.")
        self.summary_button.clicked.connect(self._review_setup)
        actions.addWidget(self.summary_button)
        self.finish_button = QPushButton("Finish")
        self.finish_button.setObjectName("firstRunFinishButton")
        self.finish_button.setToolTip("Save the choices and close setup.")
        self.finish_button.clicked.connect(lambda: self.finish(start_tour=False))
        actions.addWidget(self.finish_button)
        self.finish_tour_button = QPushButton("Finish and take the tour")
        self.finish_tour_button.setObjectName("firstRunFinishTourButton")
        self.finish_tour_button.setProperty("kind", "primary")
        self.finish_tour_button.setToolTip(
            "Save the choices, then a short tour of the main controls (about a minute)."
        )
        self.finish_tour_button.clicked.connect(lambda: self.finish(start_tour=True))
        actions.addWidget(self.finish_tour_button)
        column.addLayout(actions)
        outer.addLayout(column, 1)
        self._show_page(0)

    # -- pages --------------------------------------------------------------------------------

    def _page(self, object_name: str, title: str, *paragraphs: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        page.setObjectName(object_name)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        heading = _label(title, "firstRunPageTitle")
        heading.setAccessibleName(title)
        layout.addWidget(heading)
        for text in paragraphs:
            layout.addWidget(_label(text, "firstRunBody"))
        return page, layout

    def _welcome_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("firstRunWelcomePage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(_label("Welcome to BeatNeat", "firstRunWelcomeTitle"))
        for text in (
            "BeatNeat reads your music files, proposes corrections to their tags, covers and "
            "names, and changes nothing until you approve and apply them. Every change is "
            "backed up and can be undone.",
            "Setup takes a few minutes. Every step is optional, and you can change everything "
            "later in Settings.",
        ):
            layout.addWidget(_label(text, "firstRunBody"))
        layout.addWidget(
            _label(
                "Setup never changes your music files. Scanning only reads them, and starts only "
                "when you choose it.",
                "firstRunCaption",
            )
        )
        layout.addStretch(1)
        return page

    def _folders_page(self) -> QWidget:
        page, layout = self._page(
            "firstRunFoldersPage",
            "Choose your music folders",
            "Add each folder that holds music. BeatNeat remembers the folders and reads them "
            "only when you scan.",
        )
        self.folder_list = QListWidget()
        self.folder_list.setObjectName("firstRunFolderList")
        self.folder_list.setAccessibleName("Music folders")
        for root in self._environment.roots:
            item = QListWidgetItem(f"{root}  (already added)")
            item.setData(Qt.ItemDataRole.UserRole, "")
            item.setToolTip("Added before; Library manages it.")
            self.folder_list.addItem(item)
        self.folder_list.currentRowChanged.connect(lambda _row: self._update_folder_actions())
        layout.addWidget(self.folder_list, 1)
        row = QHBoxLayout()
        self.add_folder_button = QPushButton("Add folder")
        self.add_folder_button.setObjectName("firstRunAddFolderButton")
        self.add_folder_button.setToolTip("Choose a folder that holds music.")
        self.add_folder_button.clicked.connect(self._add_folder)
        row.addWidget(self.add_folder_button)
        self.remove_folder_button = QPushButton("Remove")
        self.remove_folder_button.setObjectName("firstRunRemoveFolderButton")
        self.remove_folder_button.setToolTip("Leave the selected new folder out.")
        self.remove_folder_button.clicked.connect(self._remove_folder)
        row.addWidget(self.remove_folder_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.recursive_checkbox = QCheckBox("Include subfolders")
        self.recursive_checkbox.setObjectName("firstRunRecursiveCheckBox")
        self.recursive_checkbox.setChecked(self._environment.default_recursive)
        self.recursive_checkbox.setToolTip("Scan every folder below the ones you add.")
        layout.addWidget(self.recursive_checkbox)
        layout.addWidget(
            _label(
                "Folders on a network share work too, for example \\\\server\\music. You can "
                "skip this step and add folders in Library later.",
                "firstRunCaption",
            )
        )
        self._update_folder_actions()
        return page

    def _identification_page(self) -> QWidget:
        from beatneat.ui.program_download import can_download

        page, layout = self._page(
            "firstRunIdentificationPage",
            "Identify your music",
            "To scan tags offline, skip straight to Review setup.",
        )
        layout.setSpacing(7)
        layout.addWidget(_label("FINGERPRINTING TOOL", "firstRunStepsLabel", wrap=False))
        self.fpcalc_status = _label("", "firstRunStatus")
        self.fpcalc_status.setAccessibleName("Fingerprinting tool status")
        layout.addWidget(self.fpcalc_status)
        fpcalc_row = QHBoxLayout()
        get_fpcalc = QPushButton("Get Chromaprint")
        get_fpcalc.setObjectName("firstRunGetFpcalcButton")
        get_fpcalc.setToolTip("Review the download details before getting fpcalc.")
        get_fpcalc.clicked.connect(self._get_fpcalc)
        get_fpcalc.setVisible(can_download("fpcalc"))
        fpcalc_row.addWidget(get_fpcalc)
        self.choose_fpcalc_button = QPushButton("Choose fpcalc…")
        self.choose_fpcalc_button.setObjectName("firstRunChooseFpcalcButton")
        self.choose_fpcalc_button.setToolTip("Point BeatNeat at fpcalc.exe on this PC.")
        self.choose_fpcalc_button.clicked.connect(self._choose_fpcalc)
        fpcalc_row.addWidget(self.choose_fpcalc_button)
        website = QPushButton("Website")
        website.setObjectName("firstRunOpenChromaprintButton")
        website.setAccessibleName("Open the Chromaprint website")
        website.setProperty("kind", "quiet")
        website.setToolTip(f"Open {CHROMAPRINT_URL} in your browser.")
        website.clicked.connect(lambda: self._callbacks.open_url(CHROMAPRINT_URL))
        fpcalc_row.addWidget(website)
        for button in (get_fpcalc, self.choose_fpcalc_button, website):
            button.setMinimumHeight(24)
        fpcalc_row.addStretch(1)
        layout.addLayout(fpcalc_row)
        layout.addSpacing(6)
        layout.addWidget(_label("ONLINE LOOKUPS", "firstRunStepsLabel", wrap=False))
        self.online_checkbox = QCheckBox("Allow online lookups")
        self.online_checkbox.setObjectName("firstRunOnlineLookupCheckBox")
        self.online_checkbox.setChecked(self._environment.online_lookup_enabled)
        self.online_checkbox.setToolTip(
            "Sends fingerprints and tags, never audio, to the services below."
        )
        layout.addWidget(self.online_checkbox)
        layout.addWidget(
            _label(
                "Sends fingerprints and tags to the services you choose. Your audio stays here.",
                "firstRunCaption",
            )
        )
        self.acoustid_checkbox = QCheckBox("Use AcoustID to recognise songs by sound")
        self.acoustid_checkbox.setObjectName("firstRunAcoustidCheckBox")
        self.acoustid_checkbox.setChecked(self._environment.acoustid_enabled)
        layout.addWidget(self.acoustid_checkbox)
        self.musicbrainz_checkbox = QCheckBox("Use MusicBrainz for releases and albums")
        self.musicbrainz_checkbox.setObjectName("firstRunMusicBrainzCheckBox")
        self.musicbrainz_checkbox.setChecked(self._environment.musicbrainz_enabled)
        layout.addWidget(self.musicbrainz_checkbox)
        key_row = QHBoxLayout()
        self.acoustid_key_edit = QLineEdit()
        self.acoustid_key_edit.setObjectName("firstRunAcoustidKeyEdit")
        self.acoustid_key_edit.setAccessibleName(ACOUSTID_APPLICATION_KEY_LABEL)
        self.acoustid_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.acoustid_key_edit.setPlaceholderText(
            "A key is stored. Type a new one to replace it."
            if self._environment.acoustid_key_stored
            else ACOUSTID_APPLICATION_KEY_LABEL
        )
        key_row.addWidget(self.acoustid_key_edit, 1)
        get_key = QPushButton(ACOUSTID_APPLICATION_KEY_LINK)
        get_key.setObjectName("firstRunGetAcoustidKeyButton")
        get_key.setProperty("kind", "quiet")
        get_key.setToolTip(f"Open {ACOUSTID_KEY_URL} in your browser.")
        get_key.clicked.connect(lambda: self._callbacks.open_url(ACOUSTID_KEY_URL))
        key_row.addWidget(get_key)
        layout.addLayout(key_row)
        self.acoustid_key_edit.setVisible(not self._environment.built_in)
        get_key.setVisible(not self._environment.built_in)
        if not self._environment.built_in:
            layout.addWidget(
                _label(
                    "Register your own application for a key. Connect account saves any "
                    "key you enter in Windows Credential Manager now.",
                    "firstRunCaption",
                )
            )
        layout.addWidget(
            _label(
                "AcoustID needs your free account to look up fingerprints. "
                "This saves your permission for online identification now, "
                "even if you close setup.",
                "firstRunCaption",
            )
        )
        self.connect_button = QPushButton("Connect account…")
        self.connect_button.setObjectName("firstRunConnectAcoustidButton")
        self.connect_button.setAccessibleName("Connect your AcoustID account")
        self.connect_button.setMinimumHeight(24)
        self.connect_button.clicked.connect(self._connect_account)
        layout.addWidget(self.connect_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.connection_status = _label("", "firstRunStatus")
        self.connection_status.setAccessibleName("AcoustID connection")
        self.connection_status.hide()
        layout.addWidget(self.connection_status)
        if self._environment.account_connected:
            self.account_connected()
        self.acoustid_key_edit.textChanged.connect(self._update_connection)
        self.acoustid_checkbox.toggled.connect(self._update_connection)
        self.online_checkbox.toggled.connect(self._update_online_options)
        self._update_online_options()
        self._show_fpcalc_status()
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setObjectName("firstRunIdentificationScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    def _plex_page(self) -> QWidget:
        page, layout = self._page(
            "firstRunPlexPage",
            "Connect Plex (optional)",
            "If Plex serves this music, BeatNeat can tell it about the files it changes, so "
            "Plex shows the new tags and covers. Skip this step if you do not use Plex.",
        )
        self.plex_checkbox = QCheckBox("Use Plex")
        self.plex_checkbox.setObjectName("firstRunPlexEnabledCheckBox")
        self.plex_checkbox.setChecked(self._environment.plex_enabled)
        layout.addWidget(self.plex_checkbox)
        self.plex_url_edit = QLineEdit(self._environment.plex_server_url)
        self.plex_url_edit.setObjectName("firstRunPlexUrlEdit")
        self.plex_url_edit.setAccessibleName("Plex server address")
        self.plex_url_edit.setPlaceholderText("http://localhost:32400")
        layout.addWidget(self.plex_url_edit)
        self.plex_token_edit = QLineEdit()
        self.plex_token_edit.setObjectName("firstRunPlexTokenEdit")
        self.plex_token_edit.setAccessibleName("Plex token")
        self.plex_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.plex_token_edit.setPlaceholderText(
            "A token is stored. Type a new one to replace it."
            if self._environment.plex_token_stored
            else "Plex token"
        )
        layout.addWidget(self.plex_token_edit)
        layout.addWidget(
            _label(
                "The token is stored in Windows Credential Manager. After setup, Test & Discover "
                "in Settings > Plex and media servers chooses the Plex music library and "
                "matches its "
                "folders.",
                "firstRunCaption",
            )
        )
        self.plex_status = _label("", "firstRunStatus")
        self.plex_status.hide()
        layout.addWidget(self.plex_status)
        self.plex_checkbox.toggled.connect(self._update_plex_fields)
        self._update_plex_fields()
        layout.addStretch(1)
        return page

    def _assistant_page(self) -> QWidget:
        page, layout = self._page(
            "firstRunAssistantPage",
            "Set up the Assistant (optional)",
            "The Assistant answers questions about your library and prepares changes for you to "
            "review. Where should its AI run?",
        )
        self.assistant_step = AssistantStep(
            self._callbacks.assistant,
            already=self._environment.assistant_now,
            sends=self._environment.assistant_sends,
            owner=self.parent(),
        )
        self.assistant_step.changed.connect(self._update_next)
        # Its longest form needs more height than the guide has at a large text size.
        scroll = QScrollArea()
        scroll.setObjectName("firstRunAssistantScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.assistant_step)
        self.assistant_step.answered.connect(
            lambda: QTimer.singleShot(0, self, lambda: self._show_answer(scroll))
        )
        layout.addWidget(scroll, 1)
        return page

    def _show_answer(self, scroll: QScrollArea) -> None:
        # Once the page is laid out with it.
        if shiboken6.isValid(scroll) and scroll.isVisible():
            scroll.ensureWidgetVisible(self.assistant_step.result_label, 0, 12)

    def _summary_page(self) -> QWidget:
        page, layout = self._page(
            "firstRunSummaryPage",
            "Ready to finish",
            "Finishing saves these choices. You can change each of them later in Settings.",
        )
        frame = QFrame()
        frame.setObjectName("firstRunSummary")
        frame_layout = QVBoxLayout(frame)
        frame_layout.setContentsMargins(16, 12, 16, 12)
        self.summary_text = _label("", "firstRunBody")
        self.summary_text.setObjectName("firstRunSummaryText")
        frame_layout.addWidget(self.summary_text)
        layout.addWidget(frame)
        self.choose_recovery_button = QPushButton("Choose where removed files go…")
        self.choose_recovery_button.setObjectName("firstRunChooseRecoveryButton")
        self.choose_recovery_button.clicked.connect(self._choose_recovery)
        layout.addWidget(self.choose_recovery_button)
        self.scan_checkbox = QCheckBox("Scan the music folders now")
        self.scan_checkbox.setObjectName("firstRunScanNowCheckBox")
        self.scan_checkbox.setToolTip(
            "Scanning reads tags and technical facts; it changes no file."
        )
        layout.addWidget(self.scan_checkbox)
        layout.addWidget(
            _label(
                "Setup changes no music file. Scanning only reads them. Help > Set up "
                "BeatNeat opens this guide again.",
                "firstRunCaption",
            )
        )
        self.finish_status = _label("", "firstRunStatus")
        self.finish_status.hide()
        layout.addWidget(self.finish_status)
        layout.addStretch(1)
        return page

    # -- navigation ---------------------------------------------------------------------------

    @property
    def page_index(self) -> int:
        return self.pages.currentIndex()

    def go_next(self) -> None:
        index = self.page_index
        if index == PLEX_STEP and not self._plex_ready():
            return
        if index + 1 < self.pages.count():
            self._show_page(index + 1)

    def go_back(self) -> None:
        if self._direct_summary:
            self._show_page(IDENTIFICATION_STEP)
        elif self.page_index > 0:
            self._show_page(self.page_index - 1)

    def _review_setup(self) -> None:
        self._show_page(self.pages.count() - 1)

    def _show_page(self, index: int) -> None:
        self._direct_summary = (
            self.page_index == IDENTIFICATION_STEP and index == self.pages.count() - 1
        )
        if self.pages.currentIndex() == ASSISTANT_STEP != index:
            self.assistant_step.leave()
        self.pages.setCurrentIndex(index)
        if index == ASSISTANT_STEP:
            self.assistant_step.begin()
        total = self.pages.count()
        self.step_count.setText(f"Step {index + 1} of {total}")
        for number, item in enumerate(self.step_items):
            state = "current" if number == index else "done" if number < index else "todo"
            if self._direct_summary and number in (PLEX_STEP, ASSISTANT_STEP):
                state = "optional"
            item.setProperty("stepState", state)
            item.setAccessibleName(f"{STEP_TITLES[number]}: {state.replace('todo', 'to do')}")
            style = item.style()
            if style is not None:
                style.unpolish(item)
                style.polish(item)
        last = index + 1 == total
        # The first step has nothing to go back to: no Back at all (a disabled one read as live).
        self.back_button.setEnabled(index > 0)
        self.back_button.setVisible(index > 0)
        self.next_button.setVisible(not last)
        self.summary_button.setVisible(index == IDENTIFICATION_STEP)
        self.finish_button.setVisible(last)
        self.finish_tour_button.setVisible(last)
        if last:
            self._show_summary()
            self.finish_tour_button.setDefault(True)
        else:
            self._update_next()

    def _update_next(self) -> None:
        """Name the way on. The Assistant step offers to skip it until it is finished; Enter and
        the strong button are then the step's own test."""

        index = self.pages.currentIndex()
        step = self.assistant_step
        skips = index == ASSISTANT_STEP and not step.ready and not self._environment.assistant_now
        optional = index == IDENTIFICATION_STEP
        self.next_button.setText(
            "Get started"
            if index == 0
            else "Plex and Assistant…"
            if optional
            else "Skip this step"
            if skips
            else "Next"
        )
        kind = "" if skips or optional else "primary"
        if self.next_button.property("kind") != kind:
            self.next_button.setProperty("kind", kind)
            self.next_button.style().unpolish(self.next_button)
            self.next_button.style().polish(self.next_button)
        tests = index == ASSISTANT_STEP and step.can_test and not step.ready
        (
            step.test_button if tests else self.summary_button if optional else self.next_button
        ).setDefault(True)

    # -- folders ------------------------------------------------------------------------------

    def _add_folder(self) -> None:
        start = self._environment.default_location
        chosen = self._callbacks.choose_folder(self, start)
        if chosen is None:
            return
        if chosen in self._new_folders or chosen in self._environment.roots:
            return
        self._new_folders.append(chosen)
        item = QListWidgetItem(str(chosen))
        item.setData(Qt.ItemDataRole.UserRole, str(chosen))
        item.setToolTip("Added when you finish setup.")
        self.folder_list.addItem(item)
        self.folder_list.setCurrentItem(item)
        self._update_folder_actions()

    def _remove_folder(self) -> None:
        item = self.folder_list.currentItem()
        value = None if item is None else item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(value, str) or not value:
            return
        self._new_folders = [folder for folder in self._new_folders if str(folder) != value]
        self.folder_list.takeItem(self.folder_list.row(item))
        self._update_folder_actions()

    def _update_folder_actions(self) -> None:
        item = self.folder_list.currentItem()
        value = None if item is None else item.data(Qt.ItemDataRole.UserRole)
        self.remove_folder_button.setEnabled(isinstance(value, str) and bool(value))

    @property
    def new_folders(self) -> tuple[Path, ...]:
        return tuple(self._new_folders)

    # -- identification and Plex --------------------------------------------------------------

    def _choose_fpcalc(self) -> None:
        chosen = self._callbacks.choose_fpcalc(self, self._fpcalc_executable)
        self._select_fpcalc(chosen)

    def _get_fpcalc(self) -> None:
        from beatneat.ui.program_download import get_program, program_blocker

        if problem := program_blocker(self):
            self.fpcalc_status.setText(problem)
            _set_tone(self.fpcalc_status, "danger")
            return
        chosen = get_program(self, "fpcalc", data_dir=self._environment.data_dir)
        if shiboken6.isValid(self):
            self._select_fpcalc(chosen)

    def _select_fpcalc(self, chosen: str | None) -> None:
        if not chosen:
            return
        self._fpcalc_executable = chosen
        self._fpcalc_available, detail = self._callbacks.check_fpcalc(chosen)
        self._environment = replace(
            self._environment,
            fingerprint_executable=chosen,
            fpcalc_available=self._fpcalc_available,
            fpcalc_detail=detail,
        )
        self._show_fpcalc_status()

    def _show_fpcalc_status(self) -> None:
        if self._fpcalc_available:
            self.fpcalc_status.setText(f"Found: {self._environment.fpcalc_detail}")
            _set_tone(self.fpcalc_status, "ok")
        else:
            self.fpcalc_status.setText(
                "Not found. Get Chromaprint or choose fpcalc to make fingerprints on this PC."
            )
            _set_tone(self.fpcalc_status, "neutral")

    def _update_online_options(self) -> None:
        online = self.online_checkbox.isChecked()
        if online and self._suggest_services:
            self._suggest_services = False
            self.acoustid_checkbox.setChecked(True)
            self.musicbrainz_checkbox.setChecked(True)
        for widget in (self.acoustid_checkbox, self.acoustid_key_edit, self.musicbrainz_checkbox):
            widget.setEnabled(online)
        self._update_connection()

    def _update_connection(self) -> None:
        available = (
            self._environment.built_in
            or self._environment.acoustid_key_stored
            or bool(self.acoustid_key_edit.text().strip())
        )
        self.connect_button.setEnabled(
            self.online_checkbox.isChecked()
            and self.acoustid_checkbox.isChecked()
            and available
            and not self._environment.account_connected
            and self._callbacks.connect_account is not None
        )

    def _connect_account(self) -> None:
        if not self.connect_button.isEnabled() or self._callbacks.connect_account is None:
            return
        self.connection_status.hide()
        if problem := self._callbacks.connect_account(self):
            self.connection_status.setText(problem)
            _set_tone(self.connection_status, "danger")
            self.connection_status.show()

    def application_key_saved(self) -> None:
        self._environment = replace(self._environment, acoustid_key_stored=True)
        self.acoustid_key_edit.clear()
        self.acoustid_key_edit.setPlaceholderText("A key is stored. Type a new one to replace it.")

    def account_connected(self) -> None:
        self._environment = replace(self._environment, account_connected=True)
        self.connect_button.hide()
        self.connection_status.setText("Connected to AcoustID.")
        _set_tone(self.connection_status, "ok")
        self.connection_status.show()
        self._update_connection()

    def _update_plex_fields(self) -> None:
        enabled = self.plex_checkbox.isChecked()
        self.plex_url_edit.setEnabled(enabled)
        self.plex_token_edit.setEnabled(enabled)
        self.plex_status.hide()

    def _plex_ready(self) -> bool:
        if not self.plex_checkbox.isChecked():
            return True
        address = self.plex_url_edit.text().strip()
        if address.startswith(("http://", "https://")) and len(address) <= 512:
            self.plex_status.hide()
            return True
        self.plex_status.setText(
            "Enter the Plex server's address, starting with http:// or https://, or clear Use Plex."
        )
        _set_tone(self.plex_status, "danger")
        self.plex_status.show()
        return False

    # -- summary and finishing ----------------------------------------------------------------

    def plan(self, *, start_tour: bool = False) -> FirstRunPlan:
        online = self.online_checkbox.isChecked()
        return FirstRunPlan(
            folders=self.new_folders,
            recursive=self.recursive_checkbox.isChecked(),
            fingerprint_executable=self._fpcalc_executable,
            online_lookup_enabled=online,
            acoustid_enabled=self.acoustid_checkbox.isChecked(),
            musicbrainz_enabled=self.musicbrainz_checkbox.isChecked(),
            plex_enabled=self.plex_checkbox.isChecked(),
            plex_server_url=self.plex_url_edit.text().strip(),
            acoustid_key=self.acoustid_key_edit.text().strip() if online else "",
            plex_token=(
                self.plex_token_edit.text().strip() if self.plex_checkbox.isChecked() else ""
            ),
            scan_now=self.scan_checkbox.isChecked() and self.scan_checkbox.isEnabled(),
            start_tour=start_tour,
            recovery=self._recovery_choice,
            assistant=self.assistant_step.choice(),
        )

    def summary_lines(self) -> tuple[str, ...]:
        plan = self.plan()
        environment = self._environment
        folders = len(environment.roots) + len(plan.folders)
        if plan.folders:
            names = ", ".join(str(folder) for folder in plan.folders)
            folder_line = f"Music folders: {len(plan.folders)} to add ({names})."
        elif folders:
            folder_line = f"Music folders: {folders} already added."
        else:
            folder_line = "Music folders: none yet. Add them in Library when you are ready."
        fpcalc_line = (
            "Fingerprinting: fpcalc found."
            if self._fpcalc_available
            else "Fingerprinting: fpcalc not found; identification waits for it."
        )
        if plan.online_lookup_enabled:
            services = [
                name
                for name, used in (
                    ("AcoustID", plan.acoustid_enabled),
                    ("MusicBrainz", plan.musicbrainz_enabled),
                )
                if used
            ]
            online_line = f"Online lookups: on ({', '.join(services) or 'no service chosen'})."
            if plan.acoustid_enabled:
                if plan.acoustid_key:
                    online_line += (
                        f" The {ACOUSTID_APPLICATION_KEY_LABEL} will be stored in Credential "
                        "Manager."
                    )
                elif not environment.acoustid_key_stored and not environment.built_in:
                    online_line += (
                        f" AcoustID needs the {ACOUSTID_APPLICATION_KEY_LABEL} before it can "
                        "identify."
                    )
                if environment.account_connected:
                    online_line += " Connected to AcoustID."
                else:
                    online_line += " Connect your free account for fingerprint lookups."
        else:
            online_line = "Online lookups: off. Everything stays on this PC."
        if plan.plex_enabled:
            plex_line = f"Plex: on, {plan.plex_server_url}."
            if plan.plex_token:
                plex_line += " The token will be stored in Credential Manager."
            plex_line += " Finish with Test & Discover in Settings > Plex and media servers."
        else:
            plex_line = "Plex: not used."
        recovery = plan.recovery
        if recovery is not None:
            folder = recovery.folder
            recycle = folder is None
        else:
            folder = Path(environment.recovery_folder) if environment.recovery_folder else None
            recycle = environment.use_recycle_bin
        if recycle:
            recovery_line = "Local removals go to the Windows Recycle Bin (no app Undo)."
        elif folder is not None:
            recovery_line = f"Recovery folder: {folder}."
        else:
            recovery_line = "You can choose a recovery folder now or before your first removal."
        return (
            folder_line,
            fpcalc_line,
            online_line,
            plex_line,
            self.assistant_step.summary_line(),
            recovery_line,
        )

    def _choose_recovery(self) -> None:
        roots = (*self._environment.roots, *self._new_folders)
        choice = choose_recovery_location(
            self, roots, roots, capacity_rule=self._environment.recovery_rule
        )
        if choice is not None:
            self._recovery_choice = choice
            self._show_summary()

    def _show_summary(self) -> None:
        self.summary_text.setText("\n".join(self.summary_lines()))
        has_folders = bool(self._environment.roots or self._new_folders)
        self.scan_checkbox.setEnabled(has_folders)
        if not has_folders:
            self.scan_checkbox.setChecked(False)
        self.scan_checkbox.setToolTip(
            "Scanning reads tags and technical facts; it changes no file."
            if has_folders
            else "Add a music folder first."
        )

    def finish(self, *, start_tour: bool) -> None:
        if not self._plex_ready():
            self._show_page(PLEX_STEP)
            return
        plan = self.plan(start_tour=start_tour)
        roots = (*self._environment.roots, *self._new_folders)
        if (
            plan.recovery is not None
            and plan.recovery.folder is not None
            and not recovery_folder_outside_library(plan.recovery.folder, roots)
        ):
            self.finish_status.setText("Choose a recovery folder outside the Library.")
            self.finish_status.show()
            return
        result = self._callbacks.apply(plan)
        self.result_of_finish = result
        if not result.complete:
            self.finish_status.setText(" ".join(result.problems))
            _set_tone(self.finish_status, "danger")
            self.finish_status.show()
            return
        self.accept()
        self.completed.emit(plan.scan_now, plan.start_tour)

    def close_work(self) -> None:
        self.assistant_step.close_work()
        self.acoustid_key_edit.setText("")
        self.plex_token_edit.setText("")

    def done(self, result: int) -> None:
        self.close_work()
        super().done(result)


__all__ = [
    "ACOUSTID_REFERENCE",
    "PLEX_REFERENCE",
    "STEP_TITLES",
    "FirstRunCallbacks",
    "FirstRunDialog",
    "FirstRunEnvironment",
    "FirstRunPlan",
    "FirstRunResult",
    "apply_first_run_plan",
    "choose_folder_dialog",
    "choose_fpcalc_dialog",
    "open_url",
    "show_saved_values",
]
