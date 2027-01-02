"""Explanations of the library integrity rows (0.8.37 part QX): the scheduled Library manifest
check and the comparison with backup copies."""

from __future__ import annotations

from beatneat.messages import Message
from beatneat.ui import messages_folder_trust as trust
from beatneat.ui.setting_details.model import SettingDetails, choice, level

_MACHINE = "Machine-local: never in a settings profile; each computer keeps its own."


def folder_trust_details(*, translated: bool = True) -> SettingDetails:
    def text(message: Message) -> str:
        return message() if translated else message.text

    return SettingDetails(
        decides=text(trust.FOLDER_TRUST_DECIDES),
        options=(
            level(text(trust.FOLDER_TRUST_RULE), text(trust.FOLDER_TRUST_NEAREST)),
            level(text(trust.FOLDER_TRUST_EMPTY), text(trust.FOLDER_TRUST_DEFAULT)),
        ),
        default=text(trust.FOLDER_TRUST_DEFAULT),
        example=text(trust.FOLDER_TRUST_EXAMPLE),
        interactions=text(trust.FOLDER_TRUST_CHOICE),
        when_to_change=text(trust.FOLDER_TRUST_WHEN),
        safety=text(trust.FOLDER_TRUST_SAFETY),
    )


DETAILS: dict[str, SettingDetails] = {
    "trusted_tag_folders": folder_trust_details(translated=False),
    "library_manifest_check_schedule": SettingDetails(
        decides=(
            "Each run writes an incremental manifest and reports files that became empty, or audio "
            "files gone or changed without a recorded move, removal or write; Weekly reads only "
            "new and changed files."
        ),
        options=(
            choice(
                "weekly",
                "Weekly · Recommended",
                "On the day and at the time below; a check reads only new and changed files.",
            ),
            choice("daily", "Daily", "Every day at the time below."),
            choice(
                "off",
                "Off",
                "Only when you ask (Library manifest check, or the comparison's Run a Library "
                "manifest check first).",
            ),
        ),
        default=(
            "Weekly, at night: often enough to catch a loss before the next backup copies it, "
            "rare enough to keep the share quiet."
        ),
        example=(
            "A copy left a few hundred files empty in a library and then in every backup made "
            "after it. A weekly check reports such a file as Empty before the next backup "
            "copies it."
        ),
        interactions=(
            "Runs in the background server (`beatneat automation api`) as an operation run with "
            "Pause, Continue and Cancel; a draining server defers it. Its findings join Compare "
            "with backup copies. The manifest follows Library manifest: files and Library "
            "manifest: decoded audio."
        ),
        when_to_change="Choose Daily for a library that changes every day, Off on a laptop.",
        safety=(
            "Read-only for the Library: only the check's manifest and report are written, in the "
            "app's data folder. A check refuses while a library root does not answer."
        ),
    ),
    "library_manifest_check_day": SettingDetails(
        decides=(
            "Only a Weekly schedule reads it: Sunday, the default, is a quiet night before new "
            "music arrives, and the night before your backup copy runs lets the check come first."
        ),
        options=(
            choice("monday", "Monday", "Every Monday at the check's time."),
            choice("tuesday", "Tuesday", "Every Tuesday at the check's time."),
            choice("wednesday", "Wednesday", "Every Wednesday at the check's time."),
            choice("thursday", "Thursday", "Every Thursday at the check's time."),
            choice("friday", "Friday", "Every Friday at the check's time."),
            choice("saturday", "Saturday", "Every Saturday at the check's time."),
            choice("sunday", "Sunday · Recommended", "Every Sunday at the check's time."),
        ),
        default="Sunday: a quiet night, before the week's new music arrives.",
        example="Sunday at 03:00: the check has read the library long before anyone plays music.",
        interactions="Used only when the schedule is Weekly.",
        when_to_change="Pick the night your backup copy runs before, so the check comes first.",
        safety="Changing it writes nothing; the check itself only reads the Library.",
        row_only=True,
    ),
    "library_manifest_check_time": SettingDetails(
        decides=(
            "The default 03:00 keeps the read away from playback, since a first check of a large "
            "library on a share may take hours; a time stays due for two hours, then counts as "
            "missed."
        ),
        options=(
            level("00:00-05:59", "At night or early morning (03:00 is the default)."),
            level("06:00-23:59", "In the day or evening: the check may compete with playback."),
        ),
        default="03:00: at night, while nobody plays music from the library.",
        example=(
            "03:00 on Sunday: the first check of a large library on a share may read for hours; "
            "later checks read only the files that changed."
        ),
        interactions=(
            "A scheduled time is due for two hours after it; later it counts as missed (see "
            "missed checks)."
        ),
        when_to_change="Choose a time the computer and the share are on but not busy.",
        safety="Changing it writes nothing; the check itself only reads the Library.",
    ),
    "library_manifest_check_missed": SettingDetails(
        decides=(
            "What happens to a scheduled check the computer missed (the server was not running at "
            "that time, or for two hours after it)."
        ),
        options=(
            choice(
                "next_clock",
                "First scheduled time of day after startup · Recommended",
                "Catch up at the first occurrence of the configured local time after startup, "
                "even on a different day from the weekly schedule.",
            ),
            choice(
                "next_time",
                "Wait for the next regular check",
                "The missed check is skipped; the next one runs at its scheduled time.",
            ),
            choice(
                "after_start",
                "Run soon after the server starts",
                "The missed check runs ten minutes after the server starts, whatever the hour.",
            ),
        ),
        default=(
            "First scheduled time of day after startup. The check runs at the chosen hour "
            "without waiting for the following week."
        ),
        example=(
            "The server starts Monday afternoon after missing Sunday at 03:00. The check "
            "catches up on Tuesday at 03:00."
        ),
        interactions="A check already running or paused is never started twice.",
        when_to_change="Choose Run soon after the server starts when the computer sleeps at night.",
        safety="Changing it writes nothing; the check itself only reads the Library.",
    ),
    "library_manifest_check_depth": SettingDetails(
        decides=(
            "Hashes record each new or changed file's SHA-256, unchanged files reusing their last "
            "entry, so a restore can be proven byte for byte; Sizes only reads folder listings "
            "yet still catches emptied files."
        ),
        options=(
            choice(
                "hashes",
                "Hashes of new and changed files · Recommended",
                "Each new or changed file's SHA-256 (and, for lossless files, the "
                "decoded-audio MD5 under Library manifest: decoded audio); unchanged files "
                "reuse the previous check's entry, so after the first check only changes are "
                "read.",
            ),
            choice(
                "sizes",
                "Sizes only",
                "Sizes and modification times from the folder listings; fast, and still catches "
                "emptied and missing files.",
            ),
        ),
        default=(
            "Hashes: the manifest can then prove a restore byte for byte, and only the first "
            "check reads every file."
        ),
        example=(
            "Hashes notice a file whose bytes changed but whose size did not; Sizes catch a file "
            "that became 0 bytes in seconds."
        ),
        interactions="A sizes-only entry is hashed by the next check that records hashes.",
        when_to_change="Choose Sizes only when the share is slow and the library very large.",
        safety="Read-only: files are read, never written.",
    ),
    "backup_compare_depth": SettingDetails(
        decides=(
            "By size reads only the folder listings, so a missing or emptied file shows quickly, "
            "while the slower hashing of every same-size pair also catches a change that kept the "
            "size. The mirror copy compared is the one at the same relative path."
        ),
        options=(
            choice(
                "sizes",
                "By size · Recommended",
                "The same size counts as unchanged; only the folder listings are read.",
            ),
            choice(
                "hashes",
                "By size and SHA-256",
                "Both copies of every same-size pair are read and hashed (slow on a share).",
            ),
        ),
        default=(
            "By size: a missing or emptied file is what music loss looks like, and listings are "
            "quick."
        ),
        example=(
            "A FLAC whose tags the app wrote has another size than its mirror copy: it is counted "
            "as written by the app either way; By size and SHA-256 also catches a same-size "
            "change."
        ),
        interactions="The scheduled manifest check records hashes of the Library side anyway.",
        when_to_change="Choose By size and SHA-256 for a thorough check of a local mirror.",
        safety="Read-only: the mirrors and the Library are read, never written.",
    ),
    "backup_compare_mirror_roots": SettingDetails(
        decides=(
            "Which folders Compare with backup copies compares with each Library root: a backup "
            "drive or share with the same folder layout, as it was when the copy was made."
        ),
        options=(
            level(
                "<library root>=<mirror folder>, one per line",
                'Up to 8 lines, both absolute; for example "M:\\Music=D:\\Backup\\Music".',
            ),
            level(
                "Empty",
                "The genre repair's mirror folders (Genre repair: mirror folders) are compared.",
            ),
        ),
        default="Empty: the same backup copies the genre repair already reads. " + _MACHINE,
        example=(
            "Two backup copies, a local drive and a NAS share: each is listed, and every audio "
            "file missing from the Library is classified."
        ),
        interactions=(
            "A pair whose mirror or Library folder does not answer is left out and reported, so a "
            "sleeping share never makes every file look missing."
        ),
        when_to_change="Set it when the comparison should use other copies than the genre repair.",
        safety="Mirror copies are only read; a restore uses the recovery folder.",
    ),
}

__all__ = ["DETAILS"]
