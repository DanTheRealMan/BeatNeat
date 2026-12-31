"""Explanation of the full-decode verification rows (Settings > Library and scanning > Damaged and
unsupported files).

0.8.37 (part RP): the Full decode check (``library.decode_verify.audit``) decodes every file from
its first frame to its last; these rows say how its findings are judged, whether a damaged file is
held from automatic writes, and how hard it reads this computer's network share.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

_READ_ONLY = (
    "The check only reads: no file is written, ffmpeg decodes to a pipe and nothing is put next "
    "to a file; a file that changes while it is read is not recorded."
)

DETAILS: dict[str, SettingDetails] = {
    "decode_verify_sensitivity": SettingDetails(
        decides=(
            "Standard marks a 4-minute MP3 with 40 decoder errors Damaged and one with 2 Worth a "
            "look, Strict counts a single corrupt frame as damage, and a FLAC MD5 mismatch is "
            "damage under every choice. The check, under Tools > Full decode check, also judges "
            "errors a minute, runs of digital silence inside the music, dropouts and audio that "
            "decodes shorter than its header says. A FLAC whose own checksum and full length prove "
            "that every sample is whole is never Damaged. A file is Verified, Worth a look, "
            "Damaged or "
            "Can't be decoded. A changed choice judges the stored measurements again without "
            "decoding anything."
        ),
        options=(
            choice(
                "strict",
                "Strict",
                "Any decoder error, any run of digital silence or a decode one second short is "
                "damage, except in a FLAC whose own checksum and length are right. Example: an "
                "MP3 with a single corrupt frame (1 error) is Damaged.",
            ),
            choice(
                "standard",
                "Standard · Recommended",
                "Damage is 3 or more decoder errors at 1 or more a minute, 3 or more runs of "
                "digital silence, or a decode more than 5 s (and 2 %) short; less is Worth a look. "
                "Example: a 4-minute MP3 with 40 errors is Damaged, one with 2 errors is Worth a "
                "look.",
            ),
            choice(
                "lenient",
                "Lenient",
                "Only heavy damage counts: 21 or more errors at 5 or more a minute, 10 or more "
                "runs of silence, or a decode more than 30 s (and 5 %) short. Example: a live set "
                "of an hour with 30 errors is Worth a look.",
            ),
        ),
        default=(
            "Standard: a single damaged frame (a scratch in a rip) does not mark a whole file "
            "damaged, while real damage does. A FLAC MD5 mismatch and a file ffmpeg cannot decode "
            "are damage under every choice."
        ),
        example=(
            "A FLAC copied over a failing disk decodes without an error, but its samples no "
            "longer match the MD5 signature in its header: Damaged, with Replace from backup "
            "offered."
        ),
        interactions=(
            "Full decode check: damaged files decides whether a damaged file is held from "
            "automatic writes. A decode shorter than the header is only Worth a look when the "
            "integrity check found the header's length wrong (Repair duration header fixes "
            "it)."
        ),
        when_to_change=(
            "Choose Strict to find every flaw before archiving a library; Lenient for a library of "
            "old rips where small flaws are expected."
        ),
        safety=_READ_ONLY,
    ),
    "decode_verify_damaged_files": SettingDetails(
        decides=(
            "Under Hold for manual review, Approve All skips a FLAC with an MD5 mismatch and Full "
            "Auto leaves it until its audio is replaced, while List only lets its tags be written "
            "as usual. Either way it is listed in Review > Damaged sources, on Home's health and "
            "in the check's window, with Replace from backup for an MP3 or FLAC."
        ),
        options=(
            choice(
                "hold",
                "Hold for manual review · Recommended",
                "It is treated like the other damaged sources: Approve All skips it and Full Auto "
                "leaves it (`source_recovery_required`); a one-row approval stays your decision. "
                "Example: a FLAC with an MD5 mismatch waits until you replace its audio.",
            ),
            choice(
                "list",
                "List only",
                "It is listed but written like any other file. Example: the same FLAC's tags are "
                "written by Full Auto; its audio stays damaged.",
            ),
        ),
        default=(
            "Hold: damaged audio is better replaced from a backup before its tags are curated, as "
            "BeatNeat does for every damaged source."
        ),
        interactions=(
            "Only a result for the file's current bytes counts: a file written or replaced since "
            "it was verified is not held."
        ),
        when_to_change="Choose List only when damaged files are kept on purpose (rare live tapes).",
        safety="Holding only stops automatic writes; it never moves, deletes or repairs a file.",
        example=(
            "If a FLAC fails its decoder checksum, Hold for manual review leaves it for an "
            "individual decision."
        ),
    ),
    "decode_verify_workers": SettingDetails(
        decides=(
            "Each decode runs below normal priority in a worker process of the shared pool, and "
            "eight at once get through about 8.4 files a second, close to what a gigabit share "
            "delivers. Machine-local: it describes this computer."
        ),
        options=(
            level("1 file", "One decode at a time, in the program's own process: the gentlest."),
            level(
                "2-7 files",
                "Fewer decodes at once: gentler on the processor and the share, slower. Measured "
                "on 4-minute files: 2 at once decode about 2 files a second, 4 about 4.5.",
            ),
            level(
                "8 files (default)",
                "Eight decodes overlap: about 8.4 files (95 MB) a second, close to what a gigabit "
                "share delivers.",
            ),
            level(
                "9-16 files",
                "More decodes at once only help with a faster disk or share; 12 measured no faster "
                "than 8.",
            ),
        ),
        default=(
            "8: the measured knee (as the network share's files read at once, Network share: "
            "files read at once). The decodes run below normal priority, so the window and "
            "Plex stay responsive."
        ),
        example=(
            "A 4-minute file takes about a second to decode on one core; with eight at once a "
            "library of 146,000 files (10,400 hours of audio) is verified in about 5 to 6 hours, "
            "about as long as a gigabit share needs to deliver its 1.3 TB."
        ),
        interactions=(
            "Full decode check: pause on a network share paces the reads of a network share; "
            "Worker processes caps the processes."
        ),
        when_to_change="Lower it when Plex or others read the share heavily while the check runs.",
        safety=_READ_ONLY,
    ),
    "decode_verify_share_pause_ms": SettingDetails(
        decides=(
            "At 250 ms after each file, the check's average read stays well below a gigabit "
            "share's capacity, and across 150,000 files the run grows by about 10 hours, spread "
            "evenly. A network share is a UNC path or a mapped network drive, and the pause lets "
            "other programs use the share between files. Local files are never paced. "
            "Machine-local: it describes this computer's path to the share."
        ),
        options=(
            level("0 ms (default)", "No pause: the check reads as fast as the decodes allow."),
            level(
                "100-1,000 ms",
                "A short pause after each file: a 4-minute MP3 is about 8 MB, so 250 ms keeps the "
                "check's average read well below a gigabit share's capacity.",
            ),
            level("1,001-5,000 ms", "A long pause: the check runs for days but is hardly felt."),
        ),
        default="0: the check is paused, continued and cancelled from its window when needed.",
        example=(
            "250 ms after each of 150,000 files adds about 10 hours to the run, spread evenly."
        ),
        interactions="Full decode check: files decoded at once decides how many files are "
        "read at once.",
        when_to_change="Raise it when Plex streaming stutters while the check runs.",
        safety=_READ_ONLY,
    ),
}
