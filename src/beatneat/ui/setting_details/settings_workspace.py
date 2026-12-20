"""Explanations of the Settings workspace's own settings: the starting profile and Always show
advanced.

The profile card above the group index shows the starting profile settings start from and how
many settings differ from it; the switch beside the search keeps every group's advanced settings
unfolded.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, off, on

DETAILS: dict[str, SettingDetails] = {
    "settings_starting_profile": SettingDetails(
        decides=(
            "Which starting profile your settings are compared with. A profile gives a value "
            "to every portable setting: its own few values, and today's default for all the "
            "others. The profile card above the Settings groups names the profile and counts "
            "the settings whose value differs from it; each of them is marked Changed from "
            "profile, and its Reset puts the profile's value back. Choosing another profile "
            "in the card sets that profile's values for every portable setting as unsaved "
            "changes: the save bar lists each one, old value to new, and nothing is saved "
            "until you press Save. Machine paths, keyring references, the speech add-on's "
            "machine settings and Network privacy are never part of a profile, so a profile "
            "never changes them. the settings presets lists the profiles, their values and "
            "what differs from the chosen one."
        ),
        options=(
            choice(
                "recommended",
                "Recommended",
                "Today's defaults: BeatNeat proposes, you review in Review, and every write "
                "asks first. A setting you change from its default counts as changed from the "
                "profile.",
            ),
            choice(
                "careful",
                "Careful",
                "Stricter proof and more questions: a duplicate needs identical audio before a "
                "copy can go, moderately sure matches wait for you, replacing a cover asks first, "
                "Plex regrouping and the post-scan sweep report instead of repairing, MPEG Layer "
                "II audio under an .mp3 name is reported instead of converted, and backups wait "
                "90 days before cleanup offers them.",
            ),
            choice(
                "hands_off",
                "Hands-off",
                "Full Auto does the routine work: new files are fingerprinted after each scan, "
                "Full Auto may approve and write sure matches with their covers, Plex is updated "
                "after each Apply and a tranche's clean pilot goes on by itself. Each Full Auto "
                "batch still asks first, and online lookups still need your consent.",
            ),
            choice(
                "tags_only",
                "Tags only",
                "Keeps your folders, file names and formats: approved changes keep each file's "
                "current path, WAV and SHN files are not converted, and MPEG Layer II audio under "
                "an .mp3 name is reported instead of converted.",
            ),
        ),
        default=(
            "Recommended: it is exactly today's defaults, so a new installation shows no setting "
            "changed from its profile, and an existing one sees how far it moved from them."
        ),
        example=(
            "You chose Recommended and set Backup retention to 60 days. The card says '1 setting "
            "changed from it' and Backup retention is marked Changed from profile; Reset puts 30 "
            "back as an unsaved change. Choosing Careful sets its nine values, and Backup "
            "retention becomes 90: the save bar lists the ten changes until you Save or Discard."
        ),
        interactions=(
            "Settings profiles (Export Portable Profile…, Import Profile…) carry the chosen "
            "profile like every portable setting. A profile's values go through the same "
            "validated save as any other change: rules without a winner, the recovery limit and "
            "every other check still apply."
        ),
        when_to_change=(
            "Choose the profile closest to how you want BeatNeat to work, then change single "
            "settings from there; the marks show what you changed."
        ),
        safety=(
            "Choosing a profile never saves by itself, never writes a file, and never turns on "
            "online lookups, a credential or a machine path. Every write keeps its preview, "
            "backup, verification, journal and Undo whatever the profile."
        ),
    ),
    "settings_show_advanced": SettingDetails(
        decides=(
            "Whether each Settings group shows its advanced settings at once. Every group lists "
            "its essential settings first; the others fold under Advanced · N settings (N rules "
            "in Albums and releases). The switch beside the Settings search keeps every fold "
            "open; it saves the moment you switch it, and only the desktop reads it."
        ),
        options=(
            on("Every section opens with its Advanced settings shown."),
            off(
                "Every group opens with its advanced settings folded; Advanced opens them for "
                "that group, and a search result or a link to an advanced setting opens its fold."
            ),
        ),
        default=(
            "Off: most people change the essentials only, and a shorter page is easier to read."
        ),
        interactions=(
            "Search finds every setting whatever the switch says, and opens the fold of the one "
            "you choose."
        ),
        when_to_change=("Turn it on if you often change advanced settings or rules."),
        safety="It changes what Settings shows, never a setting's value or how BeatNeat works.",
        example=(
            "Turn this on before opening Covers and art. Each section's Advanced settings "
            "are open when you arrive."
        ),
    ),
}
