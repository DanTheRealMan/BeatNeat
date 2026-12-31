"""Explanations of Settings > Appearance & diagnostics: Windows notifications.

When a long job finishes while the window is in the background, the desktop can also announce
its completion message as a Windows notification.
"""

from __future__ import annotations

from beatneat.messages import Message
from beatneat.ui import messages_pages as msg
from beatneat.ui.setting_details.model import SettingDetails, choice


def sounds_details(*, english: bool = False) -> SettingDetails:
    def text(message: Message) -> str:
        return message.text if english else message()

    return SettingDetails(
        decides=text(msg.SOUNDS_DECIDES),
        options=(
            choice("attention", text(msg.SOUNDS_ATTENTION), text(msg.SOUNDS_WHEN)),
            choice("never", text(msg.SOUNDS_NEVER), text(msg.SOUNDS_QUIET)),
        ),
        default=text(msg.SOUNDS_DEFAULT),
        example=text(msg.SOUNDS_EXAMPLE),
        interactions=text(msg.SOUNDS_INTERACTION),
        when_to_change=text(msg.SOUNDS_CHANGE),
        safety=text(msg.SOUNDS_SAFETY),
    )


DETAILS: dict[str, SettingDetails] = {
    "notification_sounds": sounds_details(english=True),
    "windows_notifications": SettingDetails(
        decides=(
            "Whether the desktop also tells Windows when a long job finishes while you are "
            "working in another window. When a scan, fingerprinting, an Apply, a Bulk Apply, a "
            "cover embed, a rename, a duplicate removal, a restore or an Undo that ran at least "
            "30 seconds finishes and the BeatNeat window is not the active window (it is "
            "minimized, or another program is in front), BeatNeat sends a Windows notification "
            "with the same title and detail as the completion message in its window. Clicking the "
            "notification brings the window forward on the job's result (Activity for a write, "
            "Library for a scan, Duplicates for a removal). The notification-area icon that "
            "carries it is shown only while a notification waits and goes away when the window "
            "is active again. Only the desktop application reads this setting, when Settings are "
            "saved; the background server never sends notifications."
        ),
        options=(
            choice(
                "long_jobs",
                "When a long job finishes in the background · Recommended",
                "A job of at least 30 seconds that finishes while the window is not active also "
                "sends a Windows notification. Shorter jobs, and every job while you are using the "
                "window, show only the completion message in the window's bottom-right corner.",
            ),
            choice(
                "off",
                "Off",
                "No Windows notification is ever sent. Completion messages still appear in the "
                "window, and the activity strip still shows the last result.",
            ),
        ),
        default=(
            "When a long job finishes in the background: a scan of a large library or a long "
            "batch can take minutes, and the notification saves you from checking back. Short "
            "jobs and jobs you are watching never notify, so the notifications stay rare."
        ),
        example=(
            "You start fingerprinting 3,000 tracks and switch to your browser. Twenty minutes "
            "later Windows shows 'Fingerprinted 3,000 files.' with '12 need attention.' Clicking "
            "it brings BeatNeat forward on Library. With Off, nothing appears until you return "
            "to the window, where the completion message waits in the corner."
        ),
        interactions=(
            "Windows' own notification settings and Focus assist (Do not disturb) still decide "
            "whether Windows shows the notification at all. Errors are never notifications: they "
            "stay as a banner or a dialog in the window."
        ),
        when_to_change=(
            "Turn it off if you prefer to check the window yourself, or if notifications "
            "interrupt you during long batches."
        ),
        safety=(
            "A notification only reports a result: clicking it opens a view and never starts, "
            "confirms or undoes a write. It never changes files, tags, decisions or how a job "
            "runs."
        ),
    ),
}
