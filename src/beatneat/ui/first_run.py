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
    consent_for,
    effective_privacy,
)
from beatneat.application.assistant_trial import AssistantChoice, choice_updates
from beatneat.config import UserSettings
from beatneat.domain.assistant import AssistantPrivacy, provider_label
from beatneat.domain.naming_parts import NamingError, parse_naming_pattern
from beatneat.messages import viewing_draft
from beatneat.providers.acoustid_keys import (
    ACOUSTID_APPLICATION_KEY_URL,
    packaged_application_key_state,
)
from beatneat.ui import messages_first_run as setup
from beatneat.ui import review_messages as words
from beatneat.ui.first_run_assistant import (
    AssistantStep,
    AssistantStepCallbacks,
    unchanged_assistant,
)
from beatneat.ui.first_run_text import BODY_MAXIMUM_WIDTH, callback_text, setup_count
from beatneat.ui.first_run_text import guide_label as _label
from beatneat.ui.first_run_text import set_tone as _set_tone
from beatneat.ui.recovery_suggestion import suggested_undo_folder
from beatneat.ui.removal_recovery import (
    RecoveryLocationChoice,
    choose_recovery_location,
    recovery_folder_outside_library,
    recovery_limit_text,
)

ACOUSTID_REFERENCE = "keyring:beatneat/acoustid"
PLEX_REFERENCE = "keyring:beatneat/plex"
CHROMAPRINT_URL = "https://acoustid.org/chromaprint"
ACOUSTID_KEY_URL = ACOUSTID_APPLICATION_KEY_URL

_STEP_NAMES = (
    words.STEP_WELCOME,
    words.STEP_MUSIC,
    words.STEP_IDENTIFY,
    None,
    words.STEP_ASSISTANT,
    words.STEP_SUMMARY,
)
# Keep the English names for callers. Navigation always uses the page index.
STEP_TITLES = tuple(name.text if name else "Plex" for name in _STEP_NAMES)
IDENTIFICATION_STEP, PLEX_STEP, ASSISTANT_STEP = 2, 3, 4
_STEP_STATES = {
    "current": words.CURRENT,
    "done": words.DONE,
    "todo": words.TODO,
    "optional": words.OPTIONAL,
}

# Shared services report diagnostics in English. Only localize them for display.
_CONNECTION_PROBLEMS = (
    words.SETUP_CONNECT_DISABLED,
    words.SETUP_CONNECT_FIRST,
    words.SETUP_CONNECT_KEY,
    words.SETUP_CONNECT_KEY_LONG,
    words.SETUP_CONNECT_KEYS_MATCH,
    words.SETUP_CONNECT_CONFLICT,
    words.SETUP_CONNECT_OPEN,
    words.SETUP_CONNECT_FAILED,
    words.SETUP_CONNECT_CHECK,
    words.SETUP_CONNECT_UNSAVED,
    words.SETUP_PERMISSION_FAILED,
    words.SETUP_PERMISSION_KEY_SAVED,
    words.SETUP_INSTALL_CHANGED,
    words.SETUP_RECOVERING,
    words.SETUP_RECOVERY_FAILED,
    words.SETUP_HANDOVER,
    words.SETUP_SERVER_WRITING,
    words.SETUP_SERVER_WAIT,
    words.SETUP_HELPER_WRITING,
    words.SETUP_WINDOW_WRITING,
    words.SETUP_PROCESS_WRITING,
)


def names_note(settings: UserSettings) -> str:
    """One sentence about the names and folders Apply gives songs; empty when it gives none."""

    if settings.path_update_mode == "keep_current":
        return ""
    try:
        fields = parse_naming_pattern(settings.naming_template).folder_fields
    except NamingError:
        return ""
    if "album" in fields and fields & {"album_artist", "artist"}:
        return words.NAMING_SETUP_ALBUM()
    if fields:
        return words.NAMING_SETUP_OWN()
    return words.NAMING_SETUP_FLAT()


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
    # 0.9.2: what Apply does with file and folder names under the saved settings.
    names_note: str = ""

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
            names_note=names_note(settings),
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
    undo_folder: Path | None = None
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
        messages.append(callback_text(message, words.SETUP_PLEX_URL_ERROR))
    return " ".join(messages) or words.SETUP_VALUE_INVALID()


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
            problem = words.SETUP_KEY_FAILED(provider=provider_label(choice.provider))
            try:
                restored = UserSettings.model_validate({**saved.model_dump(), **old})
            except ValidationError:
                restored = None
            if restored is not None and (saved == restored or _persist(restored, persist)):
                return restored, f"{problem} {words.SETUP_RESTORED()}"
            return saved, f"{problem} {words.SETUP_NOT_RESTORED()}"
    kept = words.SETUP_KEY_KEPT() if choice.key else words.SETUP_NO_KEY_CHANGED()
    try:
        confirmed = confirm(consent_for(saved))
    except Exception:
        return saved, f"{kept} {words.SETUP_PRIVACY_UNSAVED()}"
    if confirmed is False:
        return saved, f"{kept} {words.SETUP_PRIVACY_SESSION()}"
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
    if plan.undo_folder is not None:
        if recovery_folder_outside_library(plan.undo_folder, plan.folders):
            updates["backup_directory"] = str(plan.undo_folder)
        else:
            problems.append(words.SETUP_RECOVERY_OUTSIDE())
    if plan.recovery is not None:
        if plan.recovery.folder is None:
            updates["local_removal_destination"] = "windows_recycle_bin"
        elif recovery_folder_outside_library(plan.recovery.folder, plan.folders):
            updates["local_removal_destination"] = "managed_recovery"
            updates["backup_directory"] = str(plan.recovery.folder)
        else:
            problems.append(words.SETUP_RECOVERY_OUTSIDE())
    for secret, field_name, default_reference, failure in (
        (
            plan.acoustid_key,
            "acoustid_credential_ref",
            ACOUSTID_REFERENCE,
            words.SETUP_ACOUSTID_UNSAVED,
        ),
        (plan.plex_token, "plex_credential_ref", PLEX_REFERENCE, words.SETUP_PLEX_UNSAVED),
    ):
        if not secret.strip():
            continue
        current = getattr(settings, field_name)
        reference = current if isinstance(current, str) and current else default_reference
        try:
            store_secret(reference, secret.strip())
        except Exception:
            problems.append(failure())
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
            problems.append(words.SETUP_INVALID(detail=_validation_message(exc)))
        else:
            if not _persist(candidate, persist):
                problems.append(words.SETUP_UNSAVED())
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
            problems.append(words.SETUP_FOLDER_FAILED(path=str(folder), reason=str(exc)))
        else:
            added.append(folder)
    return FirstRunResult(
        settings=saved_settings,
        changed=changed,
        folders_added=tuple(added),
        problems=tuple(problems),
    )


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
    selected = QFileDialog.getExistingDirectory(parent, words.SETUP_FOLDER_PICKER(), start)
    return Path(selected) if selected else None


def choose_fpcalc_dialog(parent: QWidget, start: str) -> str | None:
    selected, _filter = QFileDialog.getOpenFileName(
        parent,
        words.SETUP_FPCALC_PICKER(),
        start,
        f"fpcalc (fpcalc.exe fpcalc);;{words.SETUP_PROGRAMS()} (*.exe)",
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
        self.setWindowTitle(words.SETUP_TITLE())
        self.setAccessibleName(words.SETUP_TITLE())
        self.setModal(True)
        self.resize(820, 600)
        self._environment = environment
        self._callbacks = callbacks
        self._new_folders: list[Path] = []
        self._recovery_choice: RecoveryLocationChoice | None = None
        self._suggested_for: tuple[Path, ...] | None = None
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
        steps_layout.addWidget(_label(words.SETUP(), "firstRunStepsLabel", wrap=False))
        self.step_items: list[QLabel] = []
        self._step_names = tuple(name() if name else "Plex" for name in _STEP_NAMES)
        for number, title in enumerate(self._step_names, start=1):
            item = _label(f"{number}  {title}", "firstRunStepItem", wrap=viewing_draft())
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
        self.close_button = QPushButton(words.CLOSE())
        self.close_button.setObjectName("firstRunCloseButton")
        self.close_button.setProperty("kind", "quiet")
        self.close_button.setToolTip(words.CLOSE_TIP())
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.close_button)
        actions.addStretch(1)
        self.back_button = QPushButton(words.SETUP_BACK())
        self.back_button.setObjectName("firstRunBackButton")
        self.back_button.clicked.connect(self.go_back)
        actions.addWidget(self.back_button)
        self.next_button = QPushButton(words.SETUP_NEXT())
        self.next_button.setObjectName("firstRunNextButton")
        self.next_button.setProperty("kind", "primary")
        self.next_button.setDefault(True)
        self.next_button.clicked.connect(self.go_next)
        actions.addWidget(self.next_button)
        self.summary_button = QPushButton(words.SETUP_REVIEW())
        self.summary_button.setObjectName("firstRunToSummaryButton")
        self.summary_button.setProperty("kind", "primary")
        self.summary_button.setToolTip(words.SETUP_REVIEW_TIP())
        self.summary_button.clicked.connect(self._review_setup)
        actions.addWidget(self.summary_button)
        self.finish_button = QPushButton(words.SETUP_FINISH())
        self.finish_button.setObjectName("firstRunFinishButton")
        self.finish_button.setToolTip(words.SETUP_FINISH_TIP())
        self.finish_button.clicked.connect(lambda: self.finish(start_tour=False))
        actions.addWidget(self.finish_button)
        self.finish_tour_button = QPushButton(words.SETUP_TOUR())
        self.finish_tour_button.setObjectName("firstRunFinishTourButton")
        self.finish_tour_button.setProperty("kind", "primary")
        self.finish_tour_button.setToolTip(words.SETUP_TOUR_TIP())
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
        layout.addWidget(_label(words.WELCOME(), "firstRunWelcomeTitle"))
        for text in (
            words.PROMISE(),
            words.OPTIONAL_STEPS(),
        ):
            layout.addWidget(_label(text, "firstRunBody"))
        layout.addWidget(
            _label(
                words.SCAN_PROMISE(),
                "firstRunCaption",
            )
        )
        layout.addStretch(1)
        return page

    def _folders_page(self) -> QWidget:
        page, layout = self._page(
            "firstRunFoldersPage",
            words.SETUP_FOLDERS_TITLE(),
            words.SETUP_FOLDERS_INTRO(),
        )
        if self._environment.names_note:
            layout.addWidget(_label(self._environment.names_note, "firstRunNamesNote"))
        self.folder_list = QListWidget()
        self.folder_list.setObjectName("firstRunFolderList")
        self.folder_list.setAccessibleName(words.STEP_MUSIC())
        for root in self._environment.roots:
            item = QListWidgetItem(words.SETUP_FOLDER_SAVED(path=str(root)))
            item.setData(Qt.ItemDataRole.UserRole, "")
            item.setToolTip(words.SETUP_FOLDER_SAVED_TIP())
            self.folder_list.addItem(item)
        self.folder_list.currentRowChanged.connect(lambda _row: self._update_folder_actions())
        layout.addWidget(self.folder_list, 1)
        row = QHBoxLayout()
        self.add_folder_button = QPushButton(words.SETUP_FOLDER_ADD())
        self.add_folder_button.setObjectName("firstRunAddFolderButton")
        self.add_folder_button.setToolTip(words.SETUP_FOLDER_ADD_TIP())
        self.add_folder_button.clicked.connect(self._add_folder)
        row.addWidget(self.add_folder_button)
        self.remove_folder_button = QPushButton(words.SETUP_FOLDER_REMOVE())
        self.remove_folder_button.setObjectName("firstRunRemoveFolderButton")
        self.remove_folder_button.setToolTip(words.SETUP_FOLDER_REMOVE_TIP())
        self.remove_folder_button.clicked.connect(self._remove_folder)
        row.addWidget(self.remove_folder_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.recursive_checkbox = QCheckBox(words.SETUP_RECURSIVE())
        self.recursive_checkbox.setObjectName("firstRunRecursiveCheckBox")
        self.recursive_checkbox.setChecked(self._environment.default_recursive)
        self.recursive_checkbox.setToolTip(words.SETUP_RECURSIVE_TIP())
        layout.addWidget(self.recursive_checkbox)
        layout.addWidget(
            _label(
                words.SETUP_SHARES(path=r"\\server\music"),
                "firstRunCaption",
            )
        )
        self._update_folder_actions()
        return page

    def _identification_page(self) -> QWidget:
        from beatneat.ui.program_download import can_download

        page, layout = self._page(
            "firstRunIdentificationPage",
            words.SETUP_IDENTIFY_TITLE(),
            words.SETUP_IDENTIFY_INTRO(),
        )
        layout.setSpacing(7)
        layout.addWidget(_label(setup.SOUND(), "firstRunStepsLabel"))
        self.fpcalc_status = _label("", "firstRunStatus")
        self.fpcalc_status.setAccessibleName(words.SETUP_FINGERPRINT_STATUS())
        layout.addWidget(self.fpcalc_status)
        fpcalc_row = QHBoxLayout()
        get_fpcalc = QPushButton(words.SETUP_GET_CHROMAPRINT())
        get_fpcalc.setObjectName("firstRunGetFpcalcButton")
        get_fpcalc.setToolTip(words.SETUP_GET_CHROMAPRINT_TIP())
        get_fpcalc.clicked.connect(self._get_fpcalc)
        get_fpcalc.setVisible(can_download("fpcalc"))
        fpcalc_row.addWidget(get_fpcalc)
        self.choose_fpcalc_button = QPushButton(words.SETUP_CHOOSE_FPCALC())
        self.choose_fpcalc_button.setObjectName("firstRunChooseFpcalcButton")
        self.choose_fpcalc_button.setToolTip(words.SETUP_CHOOSE_FPCALC_TIP())
        self.choose_fpcalc_button.clicked.connect(self._choose_fpcalc)
        fpcalc_row.addWidget(self.choose_fpcalc_button)
        website = QPushButton(words.SETUP_WEBSITE())
        website.setObjectName("firstRunOpenChromaprintButton")
        website.setAccessibleName(words.SETUP_WEBSITE_A11Y())
        website.setProperty("kind", "quiet")
        website.setToolTip(words.SETUP_OPEN_URL(url=CHROMAPRINT_URL))
        website.clicked.connect(lambda: self._callbacks.open_url(CHROMAPRINT_URL))
        fpcalc_row.addWidget(website)
        for button in (get_fpcalc, self.choose_fpcalc_button, website):
            button.setMinimumHeight(24)
        fpcalc_row.addStretch(1)
        layout.addLayout(fpcalc_row)
        layout.addSpacing(6)
        layout.addWidget(_label(words.SETUP_ONLINE(), "firstRunStepsLabel", wrap=False))
        self.online_checkbox = QCheckBox(words.SETUP_ALLOW_ONLINE())
        self.online_checkbox.setObjectName("firstRunOnlineLookupCheckBox")
        self.online_checkbox.setChecked(self._environment.online_lookup_enabled)
        self.online_checkbox.setToolTip(words.SETUP_ALLOW_ONLINE_TIP())
        layout.addWidget(self.online_checkbox)
        layout.addWidget(
            _label(
                words.SETUP_ALLOW_ONLINE_NOTE(),
                "firstRunCaption",
            )
        )
        self.acoustid_checkbox = QCheckBox(words.SETUP_ACOUSTID())
        self.acoustid_checkbox.setObjectName("firstRunAcoustidCheckBox")
        self.acoustid_checkbox.setChecked(self._environment.acoustid_enabled)
        layout.addWidget(self.acoustid_checkbox)
        self.musicbrainz_checkbox = QCheckBox(words.SETUP_MUSICBRAINZ())
        self.musicbrainz_checkbox.setObjectName("firstRunMusicBrainzCheckBox")
        self.musicbrainz_checkbox.setChecked(self._environment.musicbrainz_enabled)
        layout.addWidget(self.musicbrainz_checkbox)
        key_row = QVBoxLayout() if viewing_draft() else QHBoxLayout()
        self.acoustid_key_edit = QLineEdit()
        self.acoustid_key_edit.setObjectName("firstRunAcoustidKeyEdit")
        self.acoustid_key_edit.setAccessibleName(words.SETUP_ACOUSTID_KEY())
        self.acoustid_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.acoustid_key_edit.setPlaceholderText(
            words.SETUP_ACOUSTID_STORED()
            if self._environment.acoustid_key_stored
            else words.SETUP_ACOUSTID_KEY()
        )
        key_row.addWidget(self.acoustid_key_edit, 1)
        get_key = QPushButton(words.SETUP_REGISTER())
        get_key.setObjectName("firstRunGetAcoustidKeyButton")
        get_key.setProperty("kind", "quiet")
        get_key.setToolTip(words.SETUP_OPEN_URL(url=ACOUSTID_KEY_URL))
        get_key.clicked.connect(lambda: self._callbacks.open_url(ACOUSTID_KEY_URL))
        key_row.addWidget(get_key)
        layout.addLayout(key_row)
        self.acoustid_key_edit.setVisible(not self._environment.built_in)
        get_key.setVisible(not self._environment.built_in)
        if not self._environment.built_in:
            layout.addWidget(
                _label(
                    words.SETUP_REGISTER_NOTE(),
                    "firstRunCaption",
                )
            )
        layout.addWidget(
            _label(
                words.SETUP_CONNECT_NOTE(),
                "firstRunCaption",
            )
        )
        self.connect_button = QPushButton(words.SETUP_CONNECT())
        self.connect_button.setObjectName("firstRunConnectAcoustidButton")
        self.connect_button.setAccessibleName(words.SETUP_CONNECT_A11Y())
        self.connect_button.setMinimumHeight(24)
        self.connect_button.clicked.connect(self._connect_account)
        layout.addWidget(self.connect_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.connection_status = _label("", "firstRunStatus")
        self.connection_status.setAccessibleName(words.SETUP_CONNECTION())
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
            words.SETUP_PLEX_TITLE(),
            words.SETUP_PLEX_INTRO(),
        )
        self.plex_checkbox = QCheckBox(words.SETUP_USE_PLEX())
        self.plex_checkbox.setObjectName("firstRunPlexEnabledCheckBox")
        self.plex_checkbox.setChecked(self._environment.plex_enabled)
        layout.addWidget(self.plex_checkbox)
        self.plex_url_edit = QLineEdit(self._environment.plex_server_url)
        self.plex_url_edit.setObjectName("firstRunPlexUrlEdit")
        self.plex_url_edit.setAccessibleName(words.SETUP_PLEX_ADDRESS())
        self.plex_url_edit.setPlaceholderText("http://localhost:32400")
        layout.addWidget(self.plex_url_edit)
        self.plex_token_edit = QLineEdit()
        self.plex_token_edit.setObjectName("firstRunPlexTokenEdit")
        self.plex_token_edit.setAccessibleName(words.SETUP_PLEX_TOKEN())
        self.plex_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.plex_token_edit.setPlaceholderText(
            words.SETUP_PLEX_STORED()
            if self._environment.plex_token_stored
            else words.SETUP_PLEX_TOKEN()
        )
        layout.addWidget(self.plex_token_edit)
        layout.addWidget(
            _label(
                words.SETUP_PLEX_NOTE(),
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
            words.SETUP_ASSISTANT_TITLE(),
            words.SETUP_ASSISTANT_INTRO(),
        )
        self._assistant_step: AssistantStep | None = None
        self._assistant_layout = layout
        return page

    @property
    def assistant_step(self) -> AssistantStep:
        """Build the optional form only when the person reaches that step."""
        if self._assistant_step is not None:
            return self._assistant_step
        step = AssistantStep(
            self._callbacks.assistant,
            already=self._environment.assistant_now,
            sends=self._environment.assistant_sends,
            owner=self.parent(),
        )
        self._assistant_step = step
        step.changed.connect(self._update_next)
        # Its longest form needs more height than the guide has at a large text size.
        scroll = QScrollArea()
        scroll.setObjectName("firstRunAssistantScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidgetResizable(True)
        scroll.setWidget(step)
        if viewing_draft():
            # Leave room for both radio captions and keep the privacy rows together.
            scroll.setMinimumWidth(460)
            step.setMaximumWidth(BODY_MAXIMUM_WIDTH)
        step.answered.connect(lambda: QTimer.singleShot(0, self, lambda: self._show_answer(scroll)))
        self._assistant_layout.addWidget(scroll, 1)
        return step

    def _show_answer(self, scroll: QScrollArea) -> None:
        # Once the page is laid out with it.
        if shiboken6.isValid(scroll) and scroll.isVisible():
            scroll.ensureWidgetVisible(self.assistant_step.result_label, 0, 12)

    def _summary_page(self) -> QWidget:
        page, layout = self._page(
            "firstRunSummaryPage",
            words.SETUP_SUMMARY_TITLE(),
            words.SETUP_SUMMARY_INTRO(),
        )
        frame = QFrame()
        frame.setObjectName("firstRunSummary")
        frame_layout = QVBoxLayout(frame)
        frame_layout.setContentsMargins(16, 12, 16, 12)
        self.summary_text = _label("", "firstRunBody")
        self.summary_text.setObjectName("firstRunSummaryText")
        frame_layout.addWidget(self.summary_text)
        layout.addWidget(frame)
        self.recovery_edit = QLineEdit(self._environment.recovery_folder or "")
        self.recovery_edit.setObjectName("firstRunUndoFolder")
        self.recovery_edit.setAccessibleName(setup.UNDO())
        self.recovery_edit.setPlaceholderText(setup.LATER())
        label = _label(setup.UNDO(), "firstRunCaption")
        label.setBuddy(self.recovery_edit)
        layout.addWidget(label)
        layout.addWidget(self.recovery_edit)
        self.choose_recovery_button = QPushButton(words.SETUP_RECOVERY_CHOOSE())
        self.choose_recovery_button.setObjectName("firstRunChooseRecoveryButton")
        self.choose_recovery_button.clicked.connect(self._choose_recovery)
        layout.addWidget(self.choose_recovery_button)
        self.scan_checkbox = QCheckBox(words.SETUP_SCAN())
        self.scan_checkbox.setObjectName("firstRunScanNowCheckBox")
        self.scan_checkbox.setToolTip(words.SETUP_SCAN_TIP())
        layout.addWidget(self.scan_checkbox)
        layout.addWidget(
            _label(
                words.SETUP_SUMMARY_NOTE(),
                "firstRunCaption",
            )
        )
        self.finish_status = _label("", "firstRunStatus")
        self.finish_status.hide()
        layout.addWidget(self.finish_status)
        layout.addStretch(1)
        if viewing_draft():
            scroll = QScrollArea()
            scroll.setObjectName("firstRunSummaryScroll")
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            return scroll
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

    def show_identification(self) -> None:
        self._show_page(IDENTIFICATION_STEP)

    def _review_setup(self) -> None:
        self._show_page(self.pages.count() - 1)

    def _show_page(self, index: int) -> None:
        self._direct_summary = (
            self.page_index == IDENTIFICATION_STEP and index == self.pages.count() - 1
        )
        if self.pages.currentIndex() == ASSISTANT_STEP != index:
            self.assistant_step.leave()
        assistant = self.assistant_step if index == ASSISTANT_STEP else None
        self.pages.setCurrentIndex(index)
        if assistant is not None:
            assistant.begin()
        total = self.pages.count()
        self.step_count.setText(words.STEP_COUNT(step=index + 1, total=total))
        for number, item in enumerate(self.step_items):
            state = "current" if number == index else "done" if number < index else "todo"
            if self._direct_summary and number in (PLEX_STEP, ASSISTANT_STEP):
                state = "optional"
            item.setProperty("stepState", state)
            item.setAccessibleName(
                words.STEP_A11Y(name=self._step_names[number], state=_STEP_STATES[state]())
            )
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
        step = self._assistant_step if index == ASSISTANT_STEP else None
        skips = step is not None and not step.ready and not self._environment.assistant_now
        optional = index == IDENTIFICATION_STEP
        self.next_button.setText(
            words.START()
            if index == 0
            else words.SETUP_MORE()
            if optional
            else words.SETUP_SKIP()
            if skips
            else words.SETUP_NEXT()
        )
        kind = "" if skips or optional else "primary"
        if self.next_button.property("kind") != kind:
            self.next_button.setProperty("kind", kind)
            self.next_button.style().unpolish(self.next_button)
            self.next_button.style().polish(self.next_button)
        if step is not None and step.can_test and not step.ready:
            step.test_button.setDefault(True)
        else:
            (self.summary_button if optional else self.next_button).setDefault(True)

    # -- folders ------------------------------------------------------------------------------

    def _add_folder(self) -> None:
        start = self._environment.default_location
        chosen = self._callbacks.choose_folder(self, start)
        if chosen is None:
            return
        if chosen in self._new_folders or chosen in self._environment.roots:
            return
        self._new_folders.append(chosen)
        self.scan_checkbox.setChecked(True)
        item = QListWidgetItem(str(chosen))
        item.setData(Qt.ItemDataRole.UserRole, str(chosen))
        item.setToolTip(words.SETUP_FOLDER_NEW_TIP())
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
            self.fpcalc_status.setText(
                callback_text(
                    problem,
                    words.SETUP_DOWNLOAD_DISABLED,
                    words.SETUP_DOWNLOAD_WAIT,
                    words.SETUP_CLOSING,
                )
            )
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
            self.fpcalc_status.setText(setup.SETUP_READY())
            self.fpcalc_status.setToolTip(self._environment.fpcalc_detail)
            self.fpcalc_status.setAccessibleDescription(self._environment.fpcalc_detail)
            _set_tone(self.fpcalc_status, "ok")
        else:
            self.fpcalc_status.setToolTip("")
            self.fpcalc_status.setAccessibleDescription("")
            self.fpcalc_status.setText(words.SETUP_FPCALC_MISSING())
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
        if self._environment.account_connected:
            enabled = self.online_checkbox.isChecked() and self.acoustid_checkbox.isChecked()
            self.connection_status.setText(
                words.SETUP_CONNECTED() if enabled else words.SETUP_ACOUSTID_OFF()
            )
            _set_tone(self.connection_status, "ok" if enabled else "neutral")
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
            self.connection_status.setText(callback_text(problem, *_CONNECTION_PROBLEMS))
            _set_tone(self.connection_status, "danger")
            self.connection_status.show()

    def application_key_saved(self) -> None:
        self._environment = replace(self._environment, acoustid_key_stored=True)
        self.acoustid_key_edit.clear()
        self.acoustid_key_edit.setPlaceholderText(words.SETUP_ACOUSTID_STORED())

    def account_connected(self) -> None:
        self._environment = replace(self._environment, account_connected=True)
        self.connect_button.hide()
        self._update_connection()
        self.connection_status.show()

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
        self.plex_status.setText(words.SETUP_PLEX_INVALID())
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
            undo_folder=self._undo_folder(),
            assistant=self._assistant_step.choice() if self._assistant_step is not None else None,
        )

    def summary_lines(self) -> tuple[str, ...]:
        plan = self.plan()
        environment = self._environment
        folders = len(environment.roots) + len(plan.folders)
        if plan.folders:
            names = ", ".join(str(folder) for folder in plan.folders)
            folder_line = setup_count(words.SETUP_FOLDERS_NEW, len(plan.folders), names=names)
        elif folders:
            folder_line = setup_count(words.SETUP_FOLDERS_OLD, folders)
        else:
            folder_line = words.SETUP_FOLDERS_EMPTY()
        fpcalc_line = (
            words.SETUP_FINGERPRINT_READY()
            if self._fpcalc_available
            else words.SETUP_FINGERPRINT_WAIT()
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
            online_line = words.SETUP_ONLINE_ON(
                services=", ".join(services) or words.SETUP_ONLINE_NONE()
            )
            if plan.acoustid_enabled:
                if plan.acoustid_key:
                    online_line += " " + words.SETUP_ACOUSTID_SAVE()
                elif not environment.acoustid_key_stored and not environment.built_in:
                    online_line += " " + words.SETUP_ACOUSTID_MISSING()
                if environment.account_connected:
                    online_line += " " + words.SETUP_CONNECTED()
                else:
                    online_line += " " + words.SETUP_ACOUSTID_LINK()
        else:
            online_line = words.SETUP_ONLINE_OFF()
        if plan.plex_enabled:
            plex_line = words.SETUP_PLEX_ON(url=plan.plex_server_url)
            if plan.plex_token:
                plex_line += " " + words.SETUP_PLEX_SAVE()
            plex_line += " " + words.SETUP_PLEX_LATER()
        else:
            plex_line = words.SETUP_PLEX_OFF()
        recovery = plan.recovery
        if recovery is not None:
            folder = recovery.folder
            recycle = folder is None
        else:
            folder = Path(environment.recovery_folder) if environment.recovery_folder else None
            recycle = environment.use_recycle_bin
        if recycle:
            recovery_line = words.SETUP_RECYCLE()
        elif folder is not None:
            recovery_line = words.SETUP_RECOVERY_FOLDER(path=str(folder))
        else:
            recovery_line = words.SETUP_RECOVERY_LATER()
        return (
            folder_line,
            fpcalc_line,
            online_line,
            plex_line,
            self._assistant_step.summary_line()
            if self._assistant_step is not None
            else unchanged_assistant(self._environment.assistant_now),
            recovery_line,
        )

    def _undo_folder(self) -> Path | None:
        text = self.recovery_edit.text().strip()
        return Path(text) if text and text != self._environment.recovery_folder else None

    def _choose_recovery(self) -> None:
        roots = (*self._environment.roots, *self._new_folders)
        choice = choose_recovery_location(
            self, roots, roots, capacity_rule=self._environment.recovery_rule
        )
        if choice is not None:
            self._recovery_choice = choice
            self.recovery_edit.setReadOnly(choice.folder is not None)
            if choice.folder is not None:
                self.recovery_edit.setText(str(choice.folder))
            self._show_summary()

    def _show_summary(self) -> None:
        roots = (*self._environment.roots, *self._new_folders)
        if (
            self._suggested_for != roots
            and not self._environment.recovery_folder
            and self._recovery_choice is None
            and not self.recovery_edit.isModified()
        ):
            self._suggested_for = roots
            folder = suggested_undo_folder(roots, self._environment.data_dir)
            self.recovery_edit.setText(str(folder) if folder else "")
        summary = self.summary_lines()
        if not self._recovery_choice and not self._environment.recovery_folder:
            summary = summary[:-1]
        self.summary_text.setText("\n".join(summary))
        has_folders = bool(self._environment.roots or self._new_folders)
        self.scan_checkbox.setEnabled(has_folders)
        if not has_folders:
            self.scan_checkbox.setChecked(False)
        self.scan_checkbox.setToolTip(
            words.SETUP_SCAN_TIP() if has_folders else words.SETUP_SCAN_DISABLED()
        )

    def finish(self, *, start_tour: bool) -> None:
        if not self._plex_ready():
            self._show_page(PLEX_STEP)
            return
        plan = self.plan(start_tour=start_tour)
        roots = (*self._environment.roots, *self._new_folders)
        if any(
            folder is not None and not recovery_folder_outside_library(folder, roots)
            for folder in (plan.undo_folder, plan.recovery.folder if plan.recovery else None)
        ):
            self.finish_status.setText(words.SETUP_RECOVERY_OUTSIDE())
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
        if self._assistant_step is not None:
            self._assistant_step.close_work()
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
]
