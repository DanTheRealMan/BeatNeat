"""Explanations of the Plex agent-match, damaged-audio, manifest, duplicates and Plex health rows.

A reviewer's Plex agent-match override, the candidates' identity check and the files'
contradicting MusicBrainz artist ids; unsupported and zero-length audio, damaged sources'
containers and the Library manifest; the duplicates pass during a Plex outage, numbered titles
and replacement copies outside the Library; Plex health (long outages, failed database backups).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

_MACHINE = "Machine-local: never in a settings profile; each computer keeps its own."

DETAILS: dict[str, SettingDetails] = {
    "plex_agent_match_reviewer_override": SettingDetails(
        decides=(
            "When the check's verdict is anything but a mismatch, such as a confirmed match, a "
            "reviewer's pick from Plex's Fix Match list is either planned, to be matched after the "
            "preview's confirmation, or refused. The plan then says `overrides_verdict` and its "
            "confirmation id binds the override."
        ),
        options=(
            choice(
                "with_confirmation",
                "Override with the confirmation · Recommended",
                "The chosen entry is matched once the preview's confirmation is given, whatever "
                "the verdict; the journal records the verdict it overrode and the fix is undoable.",
            ),
            choice(
                "mismatch_only",
                "Mismatches only",
                "A guids choice applies to a `mismatch` only; any other verdict refuses.",
            ),
        ),
        default=(
            "Override with the confirmation: the files' own MusicBrainz ids can be the wrong "
            "act's, and the reviewer has the last word."
        ),
        example=(
            "Two bands share a name, and files of one carry the other's MusicBrainz id. Plex "
            "matches 'The Other Ones' (the Grateful Dead offshoot) to the Australian-German band, "
            "and some of the artist's files carry that band's id too, so the verdict is "
            "`match_confirmed`. The reviewer's choice of the offshoot from Plex's Fix Match list "
            "is planned and matched after the confirmation; Mismatches only refuses it."
        ),
        interactions=(
            "Plex agent match: identity check refuses a pick whose name is not the artist's; "
            "Plex agent match: files' MusicBrainz ids lists the files whose ids still name "
            "the replaced act."
        ),
        when_to_change="Choose Mismatches only to allow fixes only where the files disagree.",
        safety=(
            "Only the artist's Plex match changes, after a preview and its confirmation, "
            "journaled with the guid it had and undoable; media files are not touched."
        ),
    ),
    "plex_agent_match_identity_check": SettingDetails(
        decides=(
            "Whether the Fix Match candidates of a Plex artist are weighed against what its files "
            "say about themselves: the candidate's name against the artist's title and folder "
            "names, its MusicBrainz disambiguation and areas against the files' folders and tags "
            "(album, album artist, genre), its active years against the years the files name "
            "(MusicBrainz artist lookups, cached)."
        ),
        options=(
            choice(
                "weigh",
                "Weigh names, descriptions and years · Recommended",
                "Each candidate gets a verdict (`supported`, `neutral`, `contradicted`, "
                "`name_differs`); a pick of another name is refused (`name_differs`); a targeted "
                "audit (`rating_keys` or `names`) and a refused preview report `identity_doubt` "
                "with the guids preview of the entry that fits better.",
            ),
            choice("off", "Off", "Candidates are listed as Plex gives them; nothing is weighed."),
        ),
        default=("Weigh: two acts of one name are told apart by what MusicBrainz says about each."),
        example=(
            "'The Other Ones': the offshoot's disambiguation 'American rock band formed by former "
            "Grateful Dead members' (1998-2002) matches a folder named after the Grateful Dead "
            "and files dated 1999, so it is `supported`; the Australian-German band (1983-1993) "
            "is `contradicted` by the same years, and the audit reports `identity_doubt`."
        ),
        interactions=(
            "Read by Plex artists agent mismatch check (targeted audits only) and preview; "
            "MusicBrainz lookups need online lookups and MusicBrainz enabled (else the names "
            "alone are weighed)."
        ),
        when_to_change="Choose Off to skip the MusicBrainz lookups for a quick audit.",
        safety="Read-only: Plex, MusicBrainz and the files are only read.",
    ),
    "plex_agent_match_file_ids": SettingDetails(
        decides=(
            "What a plan does with the artist's files whose MusicBrainz artist id (album artist "
            "or artist) contradicts the chosen match: list them with the rewrite that corrects "
            "them, list them only, or not read them."
        ),
        options=(
            choice(
                "offer_rewrite",
                "List and offer the rewrite · Recommended",
                "The plan's `file_ids` lists the files and names Plex artists agent mismatch "
                "file IDs preview with its arguments; the rewrite replaces the wrong id by "
                "the chosen one through the metadata transaction (journal, verified backup, "
                "Undo).",
            ),
            choice(
                "flag_only",
                "List only",
                "The files are listed without a next step (the rewrite can still be called).",
            ),
            choice(
                "off",
                "Off",
                "No more files are read than the verdict needs; the rewrite refuses.",
            ),
        ),
        default=(
            "List and offer the rewrite: otherwise the next check reads the wrong act from the "
            "files again."
        ),
        example=(
            "After 'The Other Ones' is matched to the offshoot, the files that carry the "
            "Australian-German band's MusicBrainz id are listed; the rewrite writes the "
            "offshoot's id to their 'MusicBrainz Album Artist Id' and 'MusicBrainz Artist Id' and "
            "leaves every other tag as it is."
        ),
        interactions="Applies to the plans of Plex artists agent mismatch preview.",
        when_to_change="Choose List only to review the files before any write.",
        safety=(
            "The rewrite needs its own preview and confirmation, keeps each file's path and "
            "other tags byte for byte, and is undone with its operation id."
        ),
    ),
    "scan_unsupported_audio": SettingDetails(
        decides=(
            "Each scan records Shorten .shn, WAV, DSDIFF .dff and .iso disc images with their size "
            "and first bytes, marks those gone after a completed root scan, and counts empty ones "
            "as lost audio."
        ),
        options=(
            choice(
                "list",
                "List them · Recommended",
                "Each scan records them (present or gone after a completed root scan); empty "
                "ones count as lost audio.",
            ),
            choice("skip", "Skip them", "They are skipped silently."),
        ),
        default="List them: lost audio of any extension must be seen.",
        example=(
            "A failed copy leaves empty .shn and .wav files, and empty .tta files in a 5.1 "
            "album's folders, that no scan inventories and nothing shows; List them records each "
            "with its size and first bytes, and the empty ones count as lost audio."
        ),
        interactions=(
            "Review > Damaged sources counts the empty ones; non-empty .shn/.wav name convert "
            "lossless candidates (the lossless-conversion rule, Lossless conversion)."
        ),
        when_to_change="Choose Skip on a library without such files to save the reads.",
        safety="Read-only: at most 4 KiB of each file is read; nothing is changed or moved.",
    ),
    "zero_length_audio_report": SettingDetails(
        decides=(
            "When a 0-byte Library file of any extension gets its `zero_length` integrity "
            "finding (fail), which makes it a damaged source listed as lost audio."
        ),
        options=(
            choice(
                "at_scan",
                "When a scan sees it · Recommended",
                "The scan records the finding at once, also for a file it could not read (an "
                "inventory error), so Review > Damaged sources shows it as `lost_audio`.",
            ),
            choice(
                "on_audit",
                "When the integrity audit runs",
                "Only the audio-integrity check records it.",
            ),
        ),
        default=(
            "When a scan sees it: an empty file the integrity audit never reaches would otherwise "
            "stay unseen."
        ),
        example=(
            "Empty FLAC files a scan could not read sit as inventory errors; with When a scan "
            "sees it, the next scan lists each as lost audio with the guidance to restore it."
        ),
        interactions="Read by every library scan; Damaged sources: real container names the bytes.",
        when_to_change="Choose When the integrity audit runs to keep scans free of audits.",
        safety="Only the stored audit changes; an empty file is never deleted or written.",
    ),
    "damaged_source_container": SettingDetails(
        decides=(
            "Whether Review > Damaged sources names the container each listed file's bytes "
            "hold and whether it matches the extension."
        ),
        options=(
            choice(
                "read_container",
                "Read the container · Recommended",
                "At most two 4 KiB reads per listed file: `container`, `container_label`, "
                "`container_matches_extension` and the note on what to do.",
            ),
            choice("off", "Off", "The list shows the audit's findings only."),
        ),
        default="Read the container: a RIFF/WAVE file under .mp3 is no MP3 to repair.",
        example=(
            "Procol Harum's 'A Whiter Shade of Pale' under an .mp3 name holds RIFF/WAVE bytes "
            "that ffmpeg cannot open as MP3 in any copy; the list says 'a RIFF WAVE file' with "
            "the note on what to do."
        ),
        interactions="Applies to Review > Damaged sources.",
        when_to_change="Choose Off when the damaged sources sit on a slow share.",
        safety="Read-only: nothing is renamed or converted.",
    ),
    "library_manifest_decoded_md5": SettingDetails(
        decides=(
            "Whether Writing a library manifest records, for each lossless file (FLAC, WAV, "
            "AIFF, APE, WavPack, Shorten, True Audio), the MD5 of the audio ffmpeg decodes, "
            "besides every file's size and SHA-256."
        ),
        options=(
            choice(
                "lossless",
                "Lossless files · Recommended",
                "A restore or a re-encoded copy can be proven sample for sample; the "
                "verification reports `tags_differ_audio_same` when only tags changed.",
            ),
            choice("off", "Off", "Size and SHA-256 only (faster)."),
        ),
        default=(
            "Lossless files: a decoded-audio MD5 proves a restored lossless copy sample for "
            "sample, as the .md5/.ffp lists of live-show folders do."
        ),
        example=(
            "Damaged lossless files of a live show are restored from archive.org and verified "
            "against the PCM MD5s of the show's own .md5 list; a manifest gives every lossless "
            "file of the Library the same proof."
        ),
        interactions="Needs ffmpeg (ffmpeg executable); without it the MD5 is skipped.",
        when_to_change="Choose Off for a quick manifest of a large library.",
        safety="Read-only: only the manifest file is written, never inside a Library root.",
    ),
    "library_manifest_scope": SettingDetails(
        decides=(
            "Every file adds info .txt files, .md5 and .ffp lists and covers beside the audio, so "
            "a backup missing a show's .md5 list is caught too, while Audio files only gives a "
            "smaller manifest."
        ),
        options=(
            choice(
                "all_files",
                "Every file · Recommended",
                "Info .txt files, .md5/.ffp lists and covers too (a backup needs them all).",
            ),
            choice("audio_only", "Audio files only", "Readable and unsupported audio files."),
        ),
        default="Every file: a backup is checked as a whole.",
        example=(
            "A live-show folder's 'gd1977-05-08.md5' and its info .txt are listed with the "
            "audio, so a backup that lost them is caught too."
        ),
        interactions="Hidden and staging names are never listed; links are not followed.",
        when_to_change="Choose Audio files only for a smaller manifest.",
        safety="Read-only: only the manifest file is written.",
    ),
    "duplicates_plex_outage": SettingDetails(
        decides=(
            "What Planning duplicate removal preview and confirmation do while Plex does not "
            "answer (its playlists cannot be read, so removed copies' playlist entries could "
            "not be carried)."
        ),
        options=(
            choice(
                "pause_and_resume",
                "Say so and pause · Recommended",
                "The result starts with 'Plex unavailable' and the run pauses (`stop_reason` "
                "`plex_unreachable`); the server resumes it when Plex answers, like a tranche "
                "job's Plex outage.",
            ),
            choice(
                "refuse",
                "Refuse the groups",
                "Every group is refused `playlists_unreadable`; the result still starts with "
                "'Plex unavailable'.",
            ),
        ),
        default="Say so and pause: an outage is no reason to drop or refuse anything.",
        example=(
            "Plex answers 503 for hours while the NAS is fine. Say so and pause stops the "
            "duplicates pass and resumes it when Plex answers; Refuse the groups refuses every "
            "group. Either way the refusal is never remembered as a standing one."
        ),
        interactions=(
            "Runs paused by an outage decides whether the server resumes the run by itself."
        ),
        when_to_change="Choose Refuse to see the refused groups at once.",
        safety="No copy is removed without its playlist entries carried.",
    ),
    "duplicate_copies_numbered_titles": SettingDetails(
        decides=(
            "Whether numbered titles of one album or show (the repeated-titles rule, Repeated "
            "titles: 'Saint Stephen', 'Saint Stephen (2)') are kept apart in the duplicates "
            "audit and removal, or read as a file manager's copy marker."
        ),
        options=(
            choice(
                "distinct_performances",
                "Distinct performances · Recommended",
                "Such files are kept separate (`numbered_title`) unless their audio is identical "
                "(a real copy of the file).",
            ),
            choice(
                "copy_marker",
                "Copy markers",
                "A trailing ' (N)' is a copy marker; a fingerprint or recording proof groups the "
                "files.",
            ),
        ),
        default=(
            "Distinct performances: the repeated-titles rule creates these names for repeats in a "
            "show."
        ),
        example=(
            "The Cornell 1977-05-08 show plays Saint Stephen twice: 'Saint Stephen' and 'Saint "
            "Stephen (2)' stay; a 'Jam (2)' whose audio is the 'Jam' file's is still a copy."
        ),
        interactions="Read with Repeated titles (the repeated-titles numbering).",
        when_to_change="Choose Copy markers only when no title of the library is numbered.",
        safety="Never removes a file by itself; removals keep their preview and confirmation.",
    ),
    "replacement_copy_search": SettingDetails(
        decides=(
            "Where a tranche receipt's `needs_good_copy` looks for a replacement of a damaged "
            "source besides the Library."
        ),
        options=(
            choice(
                "library_recovery_and_recycle",
                "Library, recovery and recycle bins · Recommended",
                "Also the managed recovery folder (the backup folder) and the recycle bins at "
                "every folder level above it and the Library roots (QNAP @Recycle, Synology "
                "#recycle, a Samba share's .recycle and a drive's Windows Recycle Bin, whose "
                "renamed files are found by the names they had); each folder walked once "
                "(bounded) into a cached name index.",
            ),
            choice(
                "library_and_recovery",
                "Library and recovery",
                "The managed recovery folder too, no recycle bin.",
            ),
            choice("library_only", "Library only", "Library files only."),
        ),
        default=(
            "Library, recovery and recycle bins: the only clean copy of a damaged file can be in "
            "managed recovery or a share's recycle bin."
        ),
        example=(
            "Johnnie Taylor 'Disco Lady' has a truncated final frame in every backup; a clean "
            "320 kbps copy sits in M:\\@Recycle\\BeatNeat Recovery, and it is listed first "
            "among the `recovery_candidates`."
        ),
        interactions=(
            "Only with Damaged sources in the receipt set to With replacement copies; "
            "candidates are matched by title and act and compared by length (Duplicate "
            "copies: duration tolerance)."
        ),
        when_to_change="Choose Library only to keep a receipt from walking the shares.",
        safety=(
            "Read-only: a candidate is reported with how to bring it back; nothing is copied or "
            "restored automatically."
        ),
    ),
    "plex_database_folder": SettingDetails(
        decides=(
            "With a path this computer reaches, such as \\\\nas\\plex\\Plug-in "
            "Support\\Databases, System status and Plex status list the folder and can name "
            "0-byte '-tmp' backups and the last good one; left empty, nothing is checked. The "
            "path can be a share or a mapped drive."
        ),
        options=(
            level("Empty (default)", "The backups are not checked."),
            level("A folder", "System status and Plex status report the backups."),
        ),
        default="Empty: the folder is usually not shared; set it where it is.",
        example=(
            "With the folder set to \\\\nas\\plex\\Plug-in Support\\Databases, the check finds "
            "that the two newest scheduled backups are 0-byte '-tmp' files and names the last "
            "good backup and its date."
        ),
        interactions=f"Works with Plex database backups. {_MACHINE}",
        when_to_change="Set it once the Databases folder is reachable from this computer.",
        safety="Read-only: the folder is listed, never written; the live database is not opened.",
    ),
    "plex_database_backup_check": SettingDetails(
        decides=(
            "While the Plex database folder is reachable, each check lists it in the background, "
            "reports backups left empty or as '-tmp' and the last good one's age, and advises "
            "copying it somewhere safe. The status also flags a last good backup that is too old, "
            "no backups at all, or an unreachable folder, with the next steps."
        ),
        options=(
            choice(
                "when_reachable",
                "When the folder is reachable · Recommended",
                "Listed in the background (System status never waits) and at each Plex status.",
            ),
            choice("off", "Off", "Not checked."),
        ),
        default=(
            "When the folder is reachable: otherwise a failed Plex backup is found only by "
            "looking at the folder by hand."
        ),
        example=(
            "Two scheduled backups after the last good one are empty: it reports that Plex's "
            "scheduled database backups of those two days failed (empty or left as -tmp), that "
            "the last good backup is 7 days old, and to copy that backup somewhere safe."
        ),
        interactions=("Read with Plex database backups: maximum age and Plex health check."),
        when_to_change="Choose Off when another tool watches Plex's backups.",
        safety="Read-only: Plex's database folder is listed, never written or opened.",
    ),
    "plex_database_backup_max_age_days": SettingDetails(
        decides=(
            "Plex backs up every three days by default, so the default 7 allows two missed "
            "backups and a day, and a last good backup 8 days old is reported even without failed "
            "'-tmp' files."
        ),
        options=(
            level("1-6", "A stricter check (Plex backs up every three days by default)."),
            level("7 (default)", "Two missed backups and a day."),
            level("8-90", "A looser check."),
        ),
        default="7 days: Plex's default interval is three days.",
        example=(
            "The last good Plex backup is 8 days old: even without the failed '-tmp' files after "
            "it, the check reports it stale under the default of 7 days."
        ),
        interactions="Read with Plex database backups.",
        when_to_change="Match it to Plex's backup interval (Settings > Scheduled Tasks).",
        safety="Read-only: only when the backups are reported changes; nothing is written.",
    ),
    "plex_outage_alert_minutes": SettingDetails(
        decides=(
            "How long Plex must answer 503 (or not answer at all) before System status and "
            "Plex status report a long outage with what to do."
        ),
        options=(
            level("1-29", "Report sooner."),
            level("30 (default)", "Half an hour: longer than a restart or a scan's busy spell."),
            level("31-1440", "Report later."),
        ),
        default="30 minutes: longer than a Plex restart or a library scan's busy spell.",
        example=(
            "Plex answers 503 from 02:10 for more than six hours; at 02:40 System status "
            "reports the long outage with the next steps."
        ),
        interactions=(
            "Every Plex request this process sends tells the tracker whether Plex answers; "
            "Plex health check probes it when nothing else does."
        ),
        when_to_change="Lower it to hear of outages sooner; raise it on a busy server.",
        safety="Read-only: only when an outage is reported changes; no run is stopped by it.",
    ),
    "plex_health_check_minutes": SettingDetails(
        decides=(
            "At the default 5 minutes, a background probe keeps an outage's length in System "
            "status current even while no operation talks to Plex, and 0 keeps System status from "
            "sending any request."
        ),
        options=(
            level("0", "Never in the background: only what other operations saw."),
            level("5 (default)", "Every five minutes at most."),
            level("1-120", "That many minutes."),
        ),
        default="5 minutes: an outage is seen even while nothing talks to Plex.",
        example=(
            "During a night-long Plex outage no operation runs for hours; the background "
            "probe keeps the outage's length in System status current."
        ),
        interactions="Read with Plex outage alert and Plex database backups.",
        when_to_change="Choose 0 to keep System status from sending any request.",
        safety="Read-only: one status request to Plex and one folder listing per check.",
    ),
}

__all__ = ["DETAILS"]
