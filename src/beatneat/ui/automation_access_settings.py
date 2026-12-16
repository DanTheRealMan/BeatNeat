"""Settings rows for automation access and tag history.

Settings > Integrations > Automation access: whether the automation API server publishes its
bearer token to a file only the signed-in user can read, where; whether it issues a
playback-only token beside it, where; how long the playback bridge (a client of the running
server) waits for the server while it restarts; how long a read-only window's "Take
over writing…" waits for the server to be idle and then for its exit; and (0.8.20) whether that
window starts the drained server again when it closes; and (0.8.62) what closing the window does
to a long job it started or continued on the automation server: keep it running there, or pause
it (a job running in the window's own process always pauses on close).

Settings > Safety > Tag history: whether every Apply records the source's tags (compactly) in
its journal, so data a write did not manage stays recoverable under "Database history only".
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
)

from beatneat.automation.access import (
    PLAYBACK_TOKEN_FILE_NAME,
    TOKEN_FILE_NAME,
    default_token_directory,
)
from beatneat.config import UserSettings
from beatneat.ui.wrapping_check_box import WrappingCheckBox


class AutomationAccessSettingsGroup:
    """Build, load and read the automation-access rows of a Settings form."""

    def __init__(self, settings: UserSettings) -> None:
        directory = default_token_directory()
        self.token_file_enabled = WrappingCheckBox("Publish the API token to a user-only file")
        self.token_file_enabled.setObjectName("automationTokenFileEnabledCheckBox")
        self.token_file_enabled.setAccessibleName("Publish the automation API token file")
        self.token_file_enabled.setToolTip(
            "On by default. When the automation API server starts it writes its bearer token to "
            "a file only your Windows account can read (a protected access list with one entry; "
            "nothing is written if that cannot be set), with a connection file "
            "automation-api.json beside it, so other programs on this PC find the running "
            "server. BEATNEAT_API_TOKEN and --token still win; without them the token is "
            "kept in Windows Credential Manager and stays the same across restarts."
        )
        self.token_file = QLineEdit()
        self.token_file.setObjectName("automationTokenFileEdit")
        self.token_file.setAccessibleName("API token file")
        self.token_file.setPlaceholderText(str(directory / TOKEN_FILE_NAME))
        self.token_file.setToolTip("Leave empty for the default location shown.")
        self.playback_token_enabled = WrappingCheckBox("Issue a playback-only token")
        self.playback_token_enabled.setObjectName("automationPlaybackTokenCheckBox")
        self.playback_token_enabled.setAccessibleName("Issue a playback-only API token")
        self.playback_token_enabled.setToolTip(
            "On by default. A second token, published to its own user-only file, that may only "
            "play, stop, pause and resume tracks, read the player's status, link tracks to Plex "
            "and read the server's status and readiness; every other call is refused (403)."
        )
        self.playback_token_file = QLineEdit()
        self.playback_token_file.setObjectName("automationPlaybackTokenFileEdit")
        self.playback_token_file.setAccessibleName("Playback token file")
        self.playback_token_file.setPlaceholderText(str(directory / PLAYBACK_TOKEN_FILE_NAME))
        self.playback_token_file.setToolTip("Leave empty for the default location shown.")
        self.client_retry_seconds = QSpinBox()
        self.client_retry_seconds.setObjectName("automationClientRetrySecondsSpinBox")
        self.client_retry_seconds.setAccessibleName("Playback bridge retry window in seconds")
        self.client_retry_seconds.setRange(0, 600)
        self.client_retry_seconds.setSuffix(" s")
        self.client_retry_seconds.setToolTip(
            "How long the playback bridge (beatneat automation mcp --client, or the installed "
            "beatneat_playback_bridge.py) keeps retrying a call while the API server restarts "
            "or is replaced by a deploy. Default 45 s."
        )
        self.takeover_idle_seconds = QSpinBox()
        self.takeover_idle_seconds.setObjectName("desktopTakeoverIdleSecondsSpinBox")
        self.takeover_idle_seconds.setAccessibleName("Take over writing: idle time in seconds")
        self.takeover_idle_seconds.setRange(10, 900)
        self.takeover_idle_seconds.setSuffix(" s")
        self.takeover_idle_seconds.setToolTip(
            "Take over writing… in a read-only window: with Wait until idle (its default) the "
            "window asks the automation API server to drain only once no operation is in flight "
            "and none finished for this long; it gives up after 30 minutes having asked nothing. "
            "Default 120 s."
        )
        self.takeover_wait_minutes = QSpinBox()
        self.takeover_wait_minutes.setObjectName("desktopTakeoverWaitMinutesSpinBox")
        self.takeover_wait_minutes.setAccessibleName("Take over writing: exit wait in minutes")
        self.takeover_wait_minutes.setRange(1, 1440)
        self.takeover_wait_minutes.setSuffix(" min")
        self.takeover_wait_minutes.setToolTip(
            "Take over writing… in a read-only window: how long it waits for the drained server "
            "to exit. After that the window stays read-only, the server keeps draining, and the "
            "notice offers Let the server continue (cancel the drain). Default 60 minutes."
        )
        # 0.8.20: the drained server, started again when the window closes.
        self.restart_on_close = QComboBox()
        self.restart_on_close.setObjectName("restartDrainedServerOnCloseComboBox")
        self.restart_on_close.setAccessibleName(
            "After Take over writing, when this window closes: restart the server or leave it"
        )
        self.restart_on_close.addItem("Start the server again", "restart")
        self.restart_on_close.addItem("Leave it stopped", "leave")
        self.restart_on_close.setToolTip(
            "When a window that took over writing from this computer's automation API server "
            "closes: start that server again with the command line, folder and log it was "
            "started with (default), or leave it stopped."
        )
        # 0.8.62: a server job this window started or continued, when the window closes.
        self.server_job_on_close = QComboBox()
        self.server_job_on_close.setObjectName("serverJobOnWindowCloseComboBox")
        self.server_job_on_close.setAccessibleName(
            "When you close the window during a server job: keep it running or pause it"
        )
        self.server_job_on_close.addItem("Keep it running on the server", "keep_running")
        self.server_job_on_close.addItem("Pause it", "pause")
        self.server_job_on_close.setToolTip(
            "A long job this window started or continued on the automation server: when you "
            "close the window it keeps running there, or it pauses at its next safe point with "
            "its progress kept for Continue. A job running in the window itself always pauses "
            "and keeps its progress."
        )
        self.note = QLabel(
            "Token settings take effect the next time the automation API server starts. Tokens "
            "are never shown, logged or written anywhere else. The take-over times are used by "
            "windows that open read-only after they are saved."
        )
        self.note.setObjectName("automationAccessNote")
        self.note.setWordWrap(True)
        self.token_file_enabled.toggled.connect(self.token_file.setEnabled)
        self.playback_token_enabled.toggled.connect(self.playback_token_file.setEnabled)
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("API token file", self.token_file_enabled)
        form.addRow("Token file location", self.token_file)
        form.addRow("Playback token", self.playback_token_enabled)
        form.addRow("Playback token location", self.playback_token_file)
        form.addRow("Bridge retry window", self.client_retry_seconds)
        form.addRow("Take-over idle time", self.takeover_idle_seconds)
        form.addRow("Take-over exit wait", self.takeover_wait_minutes)
        form.addRow("After a take-over, on close", self.restart_on_close)
        form.addRow("When you close the window during a server job", self.server_job_on_close)
        form.addRow("Automation access", self.note)

    def set_values(self, settings: UserSettings) -> None:
        self.token_file_enabled.setChecked(settings.automation_token_file_enabled)
        self.token_file.setText(settings.automation_token_file or "")
        self.token_file.setEnabled(settings.automation_token_file_enabled)
        self.playback_token_enabled.setChecked(settings.automation_playback_token_enabled)
        self.playback_token_file.setText(settings.automation_playback_token_file or "")
        self.playback_token_file.setEnabled(settings.automation_playback_token_enabled)
        self.client_retry_seconds.setValue(settings.automation_client_retry_seconds)
        self.takeover_idle_seconds.setValue(settings.desktop_takeover_idle_seconds)
        self.takeover_wait_minutes.setValue(settings.desktop_takeover_wait_minutes)
        index = self.restart_on_close.findData(settings.restart_drained_server_on_close)
        self.restart_on_close.setCurrentIndex(max(0, index))
        index = self.server_job_on_close.findData(settings.server_job_on_window_close)
        self.server_job_on_close.setCurrentIndex(max(0, index))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "automation_token_file_enabled": self.token_file_enabled.isChecked(),
            "automation_token_file": self.token_file.text().strip() or None,
            "automation_playback_token_enabled": self.playback_token_enabled.isChecked(),
            "automation_playback_token_file": self.playback_token_file.text().strip() or None,
            "automation_client_retry_seconds": self.client_retry_seconds.value(),
            "desktop_takeover_idle_seconds": self.takeover_idle_seconds.value(),
            "desktop_takeover_wait_minutes": self.takeover_wait_minutes.value(),
            "restart_drained_server_on_close": str(self.restart_on_close.currentData()),
            "server_job_on_window_close": str(self.server_job_on_close.currentData()),
        }


class TagHistorySettingsGroup:
    """Settings > Safety: record each Apply's source tags in its journal."""

    def __init__(self, settings: UserSettings) -> None:
        self.journal_before_state = WrappingCheckBox(
            "Record the original tags of every write in Activity's journal"
        )
        self.journal_before_state.setObjectName("journalTagBeforeStateCheckBox")
        self.journal_before_state.setAccessibleName(
            "Record the original tags of every write in Activity's journal"
        )
        self.journal_before_state.setToolTip(
            "On by default. Every Apply stores the file's tags as they were before the write "
            "(compactly: at most 16 KB, credits and multi-valued fields first, pictures and very "
            "long values by their SHA-256) in its transaction journal. With the 'Database history "
            "only' backup strategy the backup is released after the write, so this is what makes "
            "data a write should not have touched recoverable. The tags of your files are "
            "already in the database; this adds about 1-3 KB per write."
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Tag history", self.journal_before_state)

    def set_values(self, settings: UserSettings) -> None:
        self.journal_before_state.setChecked(settings.journal_tag_before_state)

    def values(self) -> dict[str, Any]:
        return {"journal_tag_before_state": self.journal_before_state.isChecked()}
