"""Explanations of Settings > Library: duplicate copies.

The rows decide which copy of one recording a duplicates removal keeps (location, folder fit, sync
backups, whole albums, format classes, audio quality), what proves files to be copies (fingerprints,
duration tolerance, required proof, the hashing budget, album scope), what a removal carries to the
kept copy (reviewed tags, Plex playlist entries) and which past removals the re-audit leaves alone.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

DETAILS: dict[str, SettingDetails] = {
    "duplicate_copies_compare_after_scan": SettingDetails(
        decides="Run a background comparison after a desktop scan.",
        options=(
            on("Compare the full library after a scan and save the results for Duplicates."),
            off("Update the comparison only when you choose Compare copies or Compare again."),
        ),
        default="On, so the comparison starts when the scan finishes.",
        interactions="Duplicates opens with the last completed comparison after a restart.",
        example="After scanning two copies of a song, Duplicates lists their group.",
        when_to_change="Turn this off to choose when a large library is compared.",
        safety="Comparing does not write music. A removal still needs its own confirmation.",
        row_only=True,
    ),
    "duplicate_copies_collect_steps": SettingDetails(
        decides="Collect duplicate decisions when stepping through a page.",
        options=(
            on("Review the page, then preview the collected decisions together."),
            off("Preview each individual decision when you make it."),
        ),
        default="On, so you can review your choices together before confirming.",
        interactions="Applies to Step through in Duplicates.",
        example="Review three groups and preview their removals together.",
        when_to_change="Turn this off to preview each choice before reviewing another group.",
        safety="Applying either preview needs a separate confirmation.",
        row_only=True,
    ),
    "duplicate_copies_compact_threshold": SettingDetails(
        decides=(
            "At this size or larger the middle shows just the selected copy. In smaller "
            "groups you can compare it with a copy you keep when the window is wide enough."
        ),
        options=(
            level("2 to 5 copies", "Show one copy at a time in smaller groups."),
            level("6 copies", "Compare two copies side by side in groups of up to five."),
            level("7 to 30 copies", "Compare two copies side by side in larger groups too."),
        ),
        default="Six copies. In smaller groups the kept copy can stay in view.",
        interactions="A narrow window always shows one copy at a time.",
        example="With the threshold at six, select the third copy to compare it with a keeper.",
        when_to_change="Lower it to give the selected copy more room.",
        safety="All copies stay available to inspect in either layout.",
        row_only=True,
    ),
    "duplicate_copies_offer_album_override": SettingDetails(
        decides="Offer a one-group removal when the album scope keeps the copies.",
        options=(
            on("Offer a distinct preview for one proven group on different albums."),
            off("Use the saved album scope for every removal."),
        ),
        default="On, with a fresh preview and confirmation for each choice.",
        interactions="Available under Copies of one album only.",
        example="Preview removing one loose copy from a compilation while keeping the album copy.",
        when_to_change="Turn this off to prevent exceptions to the saved album scope.",
        safety="Proof, complete-album decisions, carries, recovery and confirmation all apply.",
    ),
    "duplicate_copies_remember_exclusions": SettingDetails(
        decides="Choose whether to remember extra copies and Not duplicates decisions.",
        options=(
            on("Remember extra copies by default and save new Not duplicates decisions."),
            off(
                "Keep extra copies just this time unless you tick Don\u2019t suggest. "
                "Skip Not duplicates without saving."
            ),
        ),
        default="On, so a pair you mark stays separate in later comparisons.",
        interactions=(
            "Saved pairs shows how each copy is matched and lets you forget a decision. "
            "A Library track with verified audio stays matched through managed tag edits "
            "and renames. This exact file matches only its saved path and bytes."
        ),
        example="Two live takes stay apart after you fix a tag using BeatNeat.",
        when_to_change="Turn this off to skip unfamiliar groups while listening.",
        safety="Choosing Not duplicates never changes the audio files.",
    ),
    "duplicate_copies_pattern_pilot_groups": SettingDetails(
        decides="Set how many groups the first removal preview includes.",
        options=(
            level("1 to 49 groups", "Inspect fewer groups before choosing a full preview."),
            level("50 groups", "Preview the default number of groups in the pilot."),
            level("51 to 256 groups", "Include more groups in the first preview."),
        ),
        default="50 groups, enough to sample a pattern before removing the rest.",
        interactions="Clear Start with a pilot to preview the entire pattern.",
        example="With 130 groups and a pilot of 20, the preview includes 20 groups.",
        when_to_change="Use a smaller pilot to inspect how a pattern affects your library.",
        safety="Both previews show their scope and need separate confirmation.",
        row_only=True,
    ),
    "duplicate_copies_location_priority": SettingDetails(
        decides=(
            "When the audio ranks equal, each copy takes the place of the most specific listed "
            "folder that holds it, or of the * line when none does, and the earliest place in the "
            "list wins. Equal audio means the same lossless status, effective bit rate and "
            "integrity verdict, in the order Duplicate copies: audio quality sets. the duplicate "
            "comparison ranks every group with it, the duplicate removal preview and confirmation "
            "audit the named files again with it, and Retain full albums ranks whole albums by it. "
            "The desktop Library > Duplicates window, the CLI, the HTTP API and MCP all read the "
            "same saved list, and the settings update action changes it. It decides only which "
            "copy is kept, never whether files are copies."
        ),
        options=(
            level(
                "Folder order",
                "One folder per line, best first. A copy takes the position of the most specific "
                "listed folder that holds it (a folder listed inside another listed folder "
                "decides for its own files), and a copy under no listed folder takes the position "
                "of `*`. A folder listed after `*` therefore ranks below every folder the list "
                "does not name. A Device Backups folder listed last therefore has the lowest "
                "priority. Folders compare "
                "without regard to case or a trailing backslash.",
            ),
            level(
                "`*` (every other folder)",
                "Exactly one line holds `*`, standing for every folder the list does not name. "
                "Put it first to prefer every unnamed folder over the listed ones, last to "
                "prefer every listed folder over the rest.",
            ),
            level(
                "Validation",
                "1-32 lines (blank lines are dropped): absolute folders (a drive letter and root "
                "such as `X:\\Audio\\Albums`, or a network path starting with two "
                "backslashes) and exactly one `*`, each folder named once. A list that breaks "
                "these rules is refused. Settings explains the problem.",
            ),
        ),
        default=(
            "Only `*`: no folder is preferred, so on equal audio the location never decides and "
            "the later tie-breaks do. Folder names are machine paths, so the default names none. "
            "A typical list is `X:\\Audio\\Albums`, then `*`, then `X:\\Audio\\Device Backups`: "
            "the sorted library's copy is kept first, then a copy in any other folder, and a "
            "device backup's copy last, because a sorted folder holds the curated copies and a "
            "device backup the least reliable ones."
        ),
        interactions=(
            "The audio decides first: Duplicate copies: audio quality ranks before the "
            "location. Within one position of this list, Duplicate copies: folders and "
            "Duplicate copies: sync backups decide next, then reviewed tags, the standard "
            "name (rendered by Path template, Path template) and the shorter path. "
            "Duplicate copies: retain full albums ranks whole albums by this list after "
            "their lossless share, bit rate and integrity. The list is bound into a "
            "removal's confirmation, so a change after a preview needs a new preview."
        ),
        when_to_change=(
            "Set it to your own library's folders on each computer: the default names no folder, "
            "and settings profiles do not carry this list. Add a folder whose copies you trust, "
            "or a backup folder to rank last, before you audit."
        ),
        safety=(
            "The order never groups files or outranks better audio. The audit only reads; "
            "a removal needs its preview and confirmation, moves the other copies through "
            "the library's recoverable removal to the Windows Recycle Bin (locally) or "
            "the recovery folder (on a network share), never deleting them "
            "permanently, and Undo duplicate removal brings a run's managed-recovery "
            "copies back."
        ),
        example=(
            "List M:/Music/Albums before M:/Music/Intake to prefer the Albums copy when the "
            "audio ranks equally."
        ),
    ),
    "duplicate_copies_prefer_fitting_folders": SettingDetails(
        decides=(
            "Whether, among copies whose audio and location (Duplicate copies: keep first "
            "under) rank equal, the copy whose folder fits its own tags is kept first, "
            "ahead of reviewed tags, the standard file name and the shorter path. Read by "
            "the duplicate comparison, the duplicate removal preview and confirmation and "
            "the whole-album ranking, on every interface (desktop Library > Duplicates, "
            "CLI, HTTP API, MCP) from the same saved settings; the settings update action changes "
            "it."
        ),
        options=(
            on(
                "The folder fit ranks, best first: the album's folder below the artist's folder "
                "(`REO Speedwagon\\Hi Infidelity`; a `CD1` or `Disc 2` folder counts as its "
                "album's), the album's folder (a year beside the name, or a name a path limit cut "
                "short, still counts), the artist's folder, a folder named for neither, and last "
                "an iPod's scrambled folder (`F00`-`F99`), another album's folder (most of its "
                "other files carry the album or album artist it is named for, and this copy's "
                "tags name another) and, with Duplicate copies: sync backups on, a sync tool's "
                "version or backup folder. Names fold case, typography and punctuation (`AC_DC` "
                "is AC/DC). When the fit decided, the group's reason names both folders."
            ),
            off(
                "The folder plays no part: after the location, the copy with reviewed tags, then "
                "the standard name, then the shorter path is kept. A copy in a "
                "scrambled iPod folder can then be kept over the same recording in its album's "
                "folder when its name is the standard one or its path is shorter. Duplicate "
                "copies: sync backups has no effect."
            ),
        ),
        default=(
            "On: without the folder fit the standard name or the shorter path decides, so a "
            "removal can keep `Player A\\F05\\REO Speedwagon - Tough Guys.mp3` over the copy in "
            "`REO Speedwagon\\Hi Infidelity` by the standard name, or Oasis' \"Champagne "
            "Supernova\" in Barenaked Ladies' `Stunt` folder by the shorter path. With the fit, "
            "the copy in the album's own folder is kept, and copies leave scrambled iPod folders "
            "first."
        ),
        interactions=(
            "Works within one position of Duplicate copies: keep first under and after "
            "the audio order of Duplicate copies: audio quality; it never outranks "
            "either. Duplicate copies: sync backups needs it on. Duplicate copies: retain "
            "full albums uses the fit in its album ranking. The value is bound into a "
            "removal's confirmation."
        ),
        when_to_change=(
            "Keep it on for a library filed by artist and album. Turn it off only to reproduce "
            "the choice of kept copy without the folder fit, for example to compare with an "
            "earlier audit report."
        ),
        safety=(
            "The folder fit only orders copies already proven to be one recording, after their "
            "audio and location; it never groups files, never makes a better-sounding copy lose "
            "and never moves or renames a file. A removal still needs its preview and "
            "confirmation and sends copies to the Recycle Bin or the recovery folder, "
            "never deleting them permanently."
        ),
        example=(
            "When two copies tie elsewhere in the ranking, the one filed under its own album "
            "Coastlines can come first."
        ),
    ),
    "duplicate_copies_rank_sync_backups_last": SettingDetails(
        decides=(
            "A copy inside a GoodSync or Syncthing version folder, a Synology, QNAP or Windows "
            "recycle folder, a NAS snapshot or a Time Machine backup loses to the library's own "
            "copy on equal audio and location. Read by the duplicate comparison, the duplicate "
            "removal preview and confirmation and the whole-album ranking, on every interface "
            "(desktop Library > Duplicates, CLI, HTTP API, MCP) from the same saved settings; the "
            "settings update action changes it."
        ),
        options=(
            on(
                "A copy whose path passes through one of these folders, at any depth, is a "
                "sync backup folder, the lowest folder fit: GoodSync `_gsdata_` / `_saved_`, "
                "Syncthing `.stversions`, Synology `#recycle` / `#snapshot`, QNAP `@Recycle` "
                "/ `@Recently-Snapshot`, `$RECYCLE.BIN`, `RECYCLER`, NAS `.snapshot` / "
                "`~snapshot` and Time Machine `Backups.backupdb` (names compare without "
                "regard to case; only folders count, never the file's own name). Among copies "
                "of equal audio and location, a copy in the library's own folders is kept."
            ),
            off(
                "Such folders are judged by their names like any other folder: a copy in a "
                "version folder whose own folders are named for its artist and album fits as "
                "well as the library's copy, and reviewed tags, the standard name or the shorter "
                "path decide between them."
            ),
        ),
        default=(
            "On: a sync tool's version folders (GoodSync's `...\\_gsdata_\\_saved_\\...`, for "
            "example) often hold many duplicate copies, and a copy there is a saved older "
            "version, not the library's own copy."
        ),
        interactions=(
            "Needs Duplicate copies: folders on; with the folder fit off it has no "
            "effect. It ranks after the audio (Duplicate copies: audio quality, Duplicate "
            "copies: audio quality) and the location (Duplicate copies: keep first under, "
            "Duplicate copies: keep first under), so a better-sounding copy in a version "
            "folder is still kept; listing such a folder after `*` there ranks it lower "
            "already at the location step. It also counts in the album ranking of "
            "Duplicate copies: retain full albums. Bound into a removal's confirmation."
        ),
        when_to_change=(
            "Keep it on unless your library itself lives below one of these folder names (a "
            "share whose music sits under a snapshot path, for example); then turn it off so "
            "its copies are judged by their own folder names."
        ),
        safety=(
            "It only orders copies already proven to be one recording and never touches the "
            "sync tool's folders: nothing is moved or cleaned there by the ranking. A removal "
            "still needs its preview and confirmation and sends copies to the Recycle Bin or "
            "the recovery folder, never deleting them permanently."
        ),
        example=(
            "If two otherwise equal copies sit in Albums and in a sync snapshot, the regular "
            "album folder wins on fit."
        ),
    ),
    "duplicate_copies_keep_whole_albums": SettingDetails(
        decides=(
            "Retain full albums: whether duplicate removal keeps whole albums together "
            "instead of keeping each track's best copy on its own. A whole album is the "
            "audio files directly in one folder that share an album tag and hold every "
            "track 1..N of each disc present, with at least Duplicate copies: whole album "
            "size tracks; every other file is a loose copy. Read by the duplicate "
            "comparison (each group's `album_rule`, `album_units` and reasons in words) "
            "and the duplicate removal preview and confirmation, on every interface "
            "(desktop Library > Duplicates, CLI, HTTP API, MCP) from the same saved "
            "settings."
        ),
        options=(
            on(
                "Rule 1: a copy in a whole album is never removed for a loose copy; when "
                "the loose copy is better both are kept (both kept), and other loose "
                "copies may go. Rule 2: of two or more whole albums the groups link, the "
                "best (lossless share, mean bit rate, integrity, location, folder fit, "
                "reviewed tags, standard names, shorter path) is kept whole, and another "
                "is removed whole only when every one of its files has a copy in the kept "
                "album proven at the required proof; otherwise both stay (both kept "
                "because the albums only partly overlap: a deluxe edition with extra "
                "tracks, a partial copy). A losing album is removed whole or not at all: "
                "when one of its groups is refused, the album is kept "
                "(`album_removal_blocked`). A removal must name every file of both albums "
                "(whole album missing from the selection), and an audit page also "
                "compares the albums' other tracks or leaves them undecided "
                "(`album_context_incomplete`)."
            ),
            off(
                "The per-track rule: every group keeps its one best copy wherever it "
                "is, so removals can leave an album with gaps or split two copies of one album "
                "between them (documents show `album_rule: null`)."
            ),
        ),
        default=(
            "On: whole albums stay together. The per-track rule breaks whole albums, either for "
            "a better loose copy or for another whole copy of the same album, as when two "
            'copies of Rush\'s "A Farewell To Kings" lose tracks 1, 2, 3, 5 and 6 from one copy '
            "and track 4 from the other, so neither stays whole."
        ),
        interactions=(
            "Duplicate copies: whole album size sets the fewest tracks of a whole album. "
            "Duplicate copies: required proof decides which copies cover a losing album. "
            "Duplicate copies: audio quality, keep first under, folders and sync backups "
            "rank albums as they rank copies. A group refused by Duplicate copies: "
            "albums, a damaged kept copy or a refused carry keeps its whole album. Bound "
            "into a removal's confirmation."
        ),
        when_to_change=(
            "Keep it on for a library of complete albums. Turn it off only when you want "
            "a single copy of every song whatever album it sits on and accept that "
            "removals may leave albums incomplete; Show broken albums (Show broken "
            "albums) lists the albums removals broke."
        ),
        safety=(
            "With either value the audit only reads, every removal needs its preview and "
            "confirmation, and removed copies go to the Windows Recycle Bin locally or "
            "the recovery folder on a network share, never deleted permanently; "
            "Undo duplicate removal restores a run's managed-recovery copies."
        ),
        example=(
            "If one track has a better loose copy, retaining full albums lets the ranking favor "
            "the complete album folder."
        ),
    ),
    "duplicate_copies_keep_per_format_class": SettingDetails(
        decides=(
            "How many copies of one song duplicate removal keeps when the copies are in "
            "different kinds of format. Lossless (uncompressed) formats keep every bit of "
            "the recording: FLAC, WAV, AIFF, Monkey's Audio (APE), ALAC in an M4A and WMA "
            "Lossless. Lossy (compressed) formats drop some: MP3, AAC in an M4A, Ogg "
            "Vorbis, WMA and MP2. Read by the duplicate comparison (each group's "
            "`kept_paths`, every copy's `format_class` and `successor_path`, the "
            "summary's `kept_by_format_class` and `removable_by_format_class`), the "
            "duplicate removal preview and confirmation and the planned batches "
            "(`library.duplicates.remove.batches.*`), on every interface (desktop Library "
            "> Duplicates, CLI, HTTP API, MCP); the settings update action changes it."
        ),
        options=(
            choice(
                "per_format_class",
                "Keep the best lossless and the best lossy copy",
                "When a song's copies include both classes, the best copy of each class is kept "
                "and every other copy is removed in favour of the kept copy of its own class "
                "(its playlist entries move there). Within a class the usual ranking decides "
                "(the higher bit rate, the integrity verdict, Duplicate copies: keep first "
                "under, the folder fit ...). With Retain full albums, whole albums are never "
                "broken: of whole albums holding the same songs the best lossless album and "
                "the best lossy album are kept whole (an album's class is the class of most of "
                "its tracks), another album is removed whole only for a kept album of its own "
                "class, and a loose copy is the best of its class only when no kept album has "
                "that class. Copies of one class only keep one copy.",
            ),
            choice(
                "single_best",
                "Keep one copy (the best, lossless first)",
                "One copy of every song is kept, a lossless copy over any lossy one, and of "
                "whole albums the best album only.",
            ),
        ),
        default=(
            "Keep the best lossless and the best lossy copy: when one copy of a song is in a "
            "compressed format and another in an uncompressed one, retain the best compressed "
            "track and the best uncompressed track, and remove any additional redundant tracks. "
            "A FLAC copy keeps the recording at full quality; an MP3 copy plays on devices and "
            "in places a FLAC cannot."
        ),
        example=(
            'Juniper Vale "Glasshouse" is in the library three times: an MP3 album under '
            "X:\\Audio\\Albums\\Juniper Vale\\Glasshouse, another MP3 album under "
            "X:\\Audio\\Device Backups\\Player A\\Juniper Vale\\Glasshouse and a FLAC album under "
            "X:\\Audio\\Collections\\Assorted\\Juniper Vale\\Glasshouse. With this choice the "
            "FLAC album and the Albums MP3 album (the better MP3 copy by Duplicate copies: "
            "keep first under, set here to X:\\Audio\\Albums, then `*`, then X:\\Audio\\Device "
            "Backups) are kept whole and the Device Backups album is removed whole; with Keep one "
            "copy only the FLAC album stays."
        ),
        interactions=(
            "Duplicate copies: retain full albums keeps whole albums together within each "
            "class. Duplicate copies: matching fingerprints proves a FLAC and an MP3 of "
            "one recording copies (they never share a fingerprint digest or identical "
            "audio). Duplicate copies: audio quality, keep first under and folders rank "
            "the copies within a class. Bound into a removal's confirmation."
        ),
        when_to_change=(
            "Choose Keep one copy when disk space matters more than having a lossy copy for "
            "devices beside every lossless one."
        ),
        safety=(
            "With either value the audit only reads, every removal needs its preview and "
            "confirmation, removed copies go to the Windows Recycle Bin or the recovery "
            "folder, never deleted permanently, and Undo duplicate removal "
            "restores a run's copies."
        ),
    ),
    "duplicate_copies_acoustic_match": SettingDetails(
        decides=(
            "Whether the duplicates audit compares look-alike files by their acoustic "
            "fingerprints. Two rips of one recording (another encoder, bit rate or "
            "format: MP3s at 128 and 256 kbps, an MP3 and a FLAC of one CD track) never "
            "have identical audio or the same fingerprint digest, so without a "
            "fingerprint comparison they are listed unproven and never removed. Files "
            "whose artist and title (bracketed labels aside) agree, whose durations are "
            "within Duplicate copies: duration tolerance, with the same version words "
            "(live, remix, edit ...) and channel count, and that no other proof links are "
            "compared by their Chromaprint fingerprints: aligned within about 5 seconds "
            "over at least 30 seconds, a share of differing bits of 15 % or less proves "
            "them copies; 30 % or more is another recording or "
            "performance, kept separate. Read by the duplicate "
            "comparison, the removal previews and the planned batches."
        ),
        options=(
            choice(
                "measure",
                "Compare fingerprints, measuring missing ones in memory",
                (
                    "The stored fingerprint is compared, else fpcalc measures one now (the "
                    "first two minutes, about 0.2 s a file), kept in memory for the audit, "
                    "never stored; at most 200,000 per audit (look-alikes left unmeasured are "
                    "listed unproven, the measurement limit was reached; the audit's `acoustic` "
                    "says how many were measured and compared). Fingerprinting the files "
                    "first (fingerprinting) makes later audits faster."
                ),
            ),
            choice(
                "stored",
                "Compare stored fingerprints only",
                (
                    "Only files with a stored fingerprint are compared; others stay unproven "
                    "until fingerprinting has measured them."
                ),
            ),
            choice(
                "off",
                "Do not compare fingerprints",
                "Only the other proofs count: identical audio, the same fingerprint digest, the "
                "same reviewed recording.",
            ),
        ),
        default=(
            "Compare fingerprints, measuring missing ones in memory: most repeated songs in a "
            "library are different rips of one recording that no other proof links, and many "
            "were never fingerprinted, so measuring them during the audit proves them without a "
            "separate fingerprinting pass."
        ),
        example=(
            'Juniper Vale "Paper Lanterns" (Glasshouse, 1996) is in the library as MP3s at 256 '
            "kbps (Albums\\Juniper Vale\\Glasshouse), 224 kbps (Albums\\Juniper Vale (2)\\"
            "Glasshouse) and 128 kbps (Device Backups). Their fingerprints differ in 1.6 %, 2.4 % "
            'and 3.3 % of their bits, so they are one recording; "Low Tide" from the same album '
            "differs from them in 50 %."
        ),
        interactions=(
            "Duplicate copies: required proof accepts a matching fingerprint at its "
            "fingerprint and recording levels, not at identical audio only. Duplicate "
            "copies: duration tolerance bounds the lengths compared; a length read from "
            "an MP3 header estimate is counted from its frames. The fingerprint tool is "
            "the one Fingerprinting uses (fpcalc executable)."
        ),
        when_to_change=(
            "Choose Stored only to keep an audit fast on a library you fingerprint separately; "
            "Off to remove only identical or digest-proven copies."
        ),
        safety=(
            "The audit only reads the files (fpcalc decodes them in memory); nothing is stored. "
            "A removal still needs its preview and confirmation, and removed copies are "
            "recoverable."
        ),
    ),
    "duplicate_copies_whole_album_min_tracks": SettingDetails(
        decides=(
            "A complete folder that reaches this size is kept or removed only whole, never for a "
            "loose copy, while a shorter one, such as three tracks under the default 4, follows "
            "the per-track rule. The audio files directly in one folder that share an album tag "
            "(album and album artist, else the artist) must hold every track 1..N of each disc "
            "present (N: the highest track total the disc's files carry, else the highest track "
            "number), and N summed over the discs must reach this number. Read by the duplicate "
            "comparison and the duplicate removal preview and confirmation while Retain full "
            "albums is on, and always by Show broken albums (Show broken albums), which finds the "
            "whole albums of past removals by the same rule. Every interface reads the same saved "
            "value; the settings update action changes it."
        ),
        options=(
            level(
                "2-3",
                "Small folders count: a folder holding tracks 1-2 or 1-3 (a single with its "
                "B-side, a short EP) is a whole album, so its copies are never removed for a "
                "loose copy and it is kept or removed only whole.",
            ),
            level(
                "4 (default)",
                "A folder needs at least four numbered tracks, 1..N complete, to be a whole album.",
            ),
            level(
                "5-99",
                "Only larger albums count; smaller folders are loose copies that follow the "
                "per-track rule. 99 leaves nearly every folder to the per-track rule.",
            ),
        ),
        default=(
            "4: a folder of two or three numbered tracks is not treated as an "
            "album by default, so its copies follow the per-track rule. A file without a track "
            'number is never a member, and two files at one position (a "-Copy(1)") count as '
            "one track."
        ),
        interactions=(
            "Read for audits and removals only while Duplicate copies: retain full albums "
            "is on; Broken Albums reads it either way, so a change can also change which "
            "past albums it lists. Bound into a removal's confirmation, so a change after "
            "a preview needs a new preview."
        ),
        when_to_change=(
            "Lower it to protect singles and EPs kept in their own folders; raise it when short "
            "folders of numbered tracks are fragments you want treated as loose copies. Audit "
            "again after a change."
        ),
        safety=(
            "The number only decides what counts as an album: copies are still grouped by proof "
            "alone, a whole album is still kept or removed whole, and removals still need their "
            "preview and confirmation and go to the Recycle Bin or the recovery folder, "
            "never deleted permanently. Broken Albums only reads."
        ),
        example=(
            "With a four-track minimum, a folder containing three tracks of the same album and "
            "album artist falls short of the whole-album threshold."
        ),
    ),
    "duplicate_copies_quality_order": SettingDetails(
        decides=(
            "Under the default a 320 kbps copy with an attention verdict is kept over a 192 kbps "
            "one that passes, and a damaged highest-rate copy refuses its group; integrity first "
            "keeps the 192 kbps copy. Read by the duplicate comparison, the duplicate removal "
            "preview and confirmation and the whole-album ranking of Retain full albums, on every "
            "interface (desktop Library > Duplicates, CLI, HTTP API, MCP) from the same saved "
            "settings; the settings update action changes it. Lossless (FLAC, APE, ALAC) always "
            "comes first, and lossless copies compare by format, never by their compressed rate."
        ),
        options=(
            choice(
                "lossless_bitrate_integrity",
                "Lossless, then bit rate, then integrity",
                "The higher effective bit rate the inventory stores (the VBR average; derived "
                "from the audio when the header has none) wins, and the integrity verdict only "
                "breaks a tie: a 320 kbps copy with an attention verdict is kept over a 192 kbps "
                "copy that passes. When a damaged copy has the highest rate it is the kept copy, "
                "so its group is refused and nothing is removed. Whole "
                "albums compare their mean bit rate first.",
            ),
            choice(
                "lossless_integrity_bitrate",
                "Lossless, then integrity, then bit rate",
                "The verdict wins first (pass or not yet audited, then attention, then a "
                "repairable or plain fail, then damaged) and the bit rate breaks a tie: the 192 "
                "kbps copy that passes is kept, and a damaged copy ranks below every healthy one, "
                "so it can be the copy removed. Whole albums compare their worst verdict, then "
                "the share passing, before the mean bit rate.",
            ),
        ),
        default=(
            "Lossless, then bit rate, then integrity: a higher bit rate keeps more of the "
            "recording and the integrity verdict breaks a tie, while a damaged copy with the "
            "highest rate refuses its group rather than being removed. A kept copy never "
            "audited gets a bounded structural check in memory (nothing stored), and the group "
            "is ranked again when that verdict changes its place."
        ),
        interactions=(
            "Ranks before Duplicate copies: keep first under, Duplicate copies: folders "
            "and the other tie-breaks, which decide only between copies whose audio ranks "
            "equal. Duplicate copies: retain full albums ranks whole albums in the same "
            "order. Bound into a removal's confirmation."
        ),
        when_to_change=(
            "Choose integrity first when you would rather keep a clean lower-rate copy than a "
            "higher-rate copy the integrity check flags, or when damaged high-rate copies keep "
            "groups from being removed."
        ),
        safety=(
            "Either order only chooses among copies already proven to be one recording; a "
            "damaged kept copy always refuses its group, and removals still need their preview "
            "and confirmation and go to the Recycle Bin or the recovery folder, never "
            "deleted permanently."
        ),
        example=(
            "If one lossy copy has a higher bit rate and the other has a better integrity "
            "verdict, choose which of those results takes priority."
        ),
    ),
    "duplicate_copies_duration_tolerance_seconds": SettingDetails(
        decides=(
            "How close the durations of two files must be for a stored-fingerprint or "
            "reviewed-recording proof to make them one recording; two files of one group "
            "that are not identical audio must agree within it too, else the group is not "
            "formed. Read by the duplicate comparison and by the "
            "duplicate removal preview and confirmation (which audit the named files "
            "again), on every interface from the same saved settings; the settings update action "
            "changes it. It also widens the database search for look-alikes (the same "
            "folded artist and title within the tolerance plus 3 seconds). Identical "
            "audio needs no tolerance: such files are compared only when their durations "
            "are within 0.5 s, whatever this value."
        ),
        options=(
            level(
                "0 s",
                (
                    "A fingerprint or recording proof holds only when the stored durations "
                    "are equal; any difference is reported kept apart with "
                    "kept apart because of the length difference."
                ),
            ),
            level(
                "0.5-2 s",
                "Small differences between copies of one recording are accepted; a cut seconds "
                "longer or shorter stays separate.",
            ),
            level(
                "2.5-10 s (maximum 10)",
                "Larger differences are accepted, so an edit that shares the album cut's "
                "fingerprint can be grouped with it and one of them removed. The version words "
                "(live, remix, edit, remaster ...) and the channel count must still agree.",
            ),
        ),
        default=(
            "2 seconds: Chromaprint fingerprints only the first 120 seconds, so an edit and the "
            "album cut can share a fingerprint, and the tolerance keeps such cuts apart. In "
            "practice a duration difference is the most frequent reason look-alike files stay "
            "apart."
        ),
        interactions=(
            "Duplicate copies: required proof decides whether groups resting on a "
            "fingerprint or recording proof can be removed at all; with Identical audio "
            "only they are listed, never removed. Bound into a removal's confirmation."
        ),
        when_to_change=(
            "Lower it when different cuts of one song are being grouped. Raise it a little "
            "when copies of one recording are kept apart because of their length. "
            "Compare again before removing."
        ),
        safety=(
            "The tolerance never overrides the version words or the channel count: a live, "
            "remix or edit title, or mono against stereo, stays separate at any value. The "
            "audit only reads; removals still need their preview and confirmation and never "
            "delete permanently."
        ),
        example=(
            "With a two-second limit, a one-second gap fits the duration check. A five-second "
            "gap needs another basis before the tracks can group."
        ),
    ),
    "duplicate_copies_required_proof": SettingDetails(
        decides=(
            "The weakest proof that lets the duplicate removal preview and confirmation "
            "remove a group's other copies. the duplicate comparison lists every proven "
            "group whatever this value and marks one whose proof is weaker below the "
            "required proof (not removable); a group's proof is the weakest link that "
            "joins it. Every interface (desktop Library > Duplicates, CLI, HTTP API, MCP) "
            "reads the same saved value; the settings update action changes it."
        ),
        options=(
            choice(
                "recording",
                "Any proof: identical audio, fingerprint or reviewed recording",
                "Groups proven by identical files or identical audio (the audio payload with "
                "every tag excluded), by the same stored Chromaprint fingerprint, or by the same "
                "MusicBrainz recording a reviewer approved (title, primary artist and duration "
                "agreeing) can be removed. Fingerprint and recording proofs also need the "
                "durations within the tolerance and the same version words and channel count.",
            ),
            choice(
                "fingerprint",
                "Identical audio or the same (or matching) fingerprint",
                (
                    "Groups that rest on a reviewed recording are listed below the required "
                    "proof and never removed; identical-audio and fingerprint groups can be, "
                    "a matching fingerprint (Duplicate copies: matching fingerprints) too."
                ),
            ),
            choice(
                "identical_audio",
                "Identical audio only",
                "Only identical files or identical audio payloads can be removed; every "
                "fingerprint or recording group is listed, never removed.",
            ),
        ),
        default=(
            "Any proof: every proof the audit accepts already requires the copies to agree on "
            "duration, version words and channel count, and a stricter level leaves a large "
            "share of proven groups (those resting on a fingerprint or a reviewed recording) "
            "unremovable."
        ),
        interactions=(
            "Duplicate copies: retain full albums removes a losing whole album only when "
            "every one of its files has a copy in the kept album proven at this level, so "
            "a stricter value keeps more albums (both kept because the albums only partly "
            "overlap). Duplicate copies: duration tolerance governs fingerprint and "
            "recording proofs. Bound into a removal's confirmation."
        ),
        when_to_change=(
            "Choose Identical audio only for a first pilot, or when stored fingerprints "
            "or reviewed identifications are in doubt. Fingerprinting (fingerprinting) "
            "can prove groups the audit lists as unproven."
        ),
        safety=(
            "No value removes an unproven or kept-separate group, and a weaker proof is "
            "never counted as a stronger one. Removals still need their preview and "
            "confirmation and go to the Recycle Bin or the recovery folder, never "
            "deleted permanently; Undo duplicate removal brings a run back."
        ),
        example=(
            "Choose identical audio only to review a fingerprint-only group without making it "
            "eligible for removal."
        ),
    ),
    "duplicate_copies_carry_metadata": SettingDetails(
        decides=(
            "When on, a removal first writes the removed copy's reviewed values, from title to "
            "publisher, onto the surviving file with a verified backup and Undo, and removes "
            "nothing if that write fails. Reviewed means the file is exactly what a BeatNeat "
            "write that went through Review produced, or a reviewer marked it Verified correct as "
            "is. Read by the duplicate comparison (each group's planned `carry`) and the duplicate "
            "removal preview and confirmation, on every interface (desktop Library > Duplicates, "
            "CLI, HTTP API, MCP) from the same saved settings; the settings update action changes "
            "it."
        ),
        options=(
            on(
                "The reviewed values (title, artist, album artist, album, track and disc numbers "
                "and totals, date, genre, composer, producer, publisher: the values the last "
                "write journaled, or the verified tags) are written to the kept copy before the "
                "removal, through the metadata transaction: one approved transaction-only "
                "`duplicate-copies` decision per file, journal, verified backup, staged copy, "
                "verification and Undo per the backup strategy; the kept copy keeps its path. A "
                "carried title naming another version than the kept copy's refuses the group "
                "(`carry_version_differs`), a kept copy that cannot receive the carry refuses it "
                "(`carry_refused`), a carry needs a recovery folder, "
                "and a group whose carry fails at execute removes nothing."
            ),
            off(
                "Nothing is carried: the kept copy keeps its own unreviewed tags, the removed "
                "copy goes to the Recycle Bin or the recovery folder with its reviewed tags, and a "
                "version difference in the reviewed title no longer refuses the group."
            ),
        ),
        default=(
            "On, so the library keeps the reviewed values when the better copy was never "
            "reviewed; a carry that would change the version refuses its group instead "
            "(`carry_version_differs`)."
        ),
        interactions=(
            "Duplicate copies: compilation albums holds back a carry whose album is a "
            "compilation and has no effect while this is off. A carried album counts as "
            "the kept copy's album for Duplicate copies: albums. The write needs Backup "
            "directory, and Backup strategy decides whether Undo duplicate removal can "
            "undo a carry. Bound into a removal's confirmation."
        ),
        when_to_change=(
            "Keep it on while you review tags. Turn it off when unreviewed kept copies should "
            "keep their own tags, for example when you plan to review the kept copies afresh."
        ),
        safety=(
            "A carry never renames or moves the kept copy and never runs without its "
            "verified backup and Undo; the removed copy is never deleted permanently. "
            "Undo duplicate removal restores the old tags with either backup setting."
        ),
        example=(
            "If the removed copy has a reviewed artist credit and the kept copy is unreviewed, "
            "the removal preview can offer to carry that credit."
        ),
    ),
    "duplicate_copies_carry_skip_compilations": SettingDetails(
        decides=(
            "When on, a carry is held if the album artist is Various Artists, the recorded "
            "MusicBrainz release type is a compilation, or the album belongs to a series such as "
            "Promo Only or Kidz Bop. Read by the duplicate comparison (the group's `carry` says "
            "`held: held because it came from a compilation` with the reason) and the duplicate "
            "removal preview and confirmation (`carries_held_compilation` and its count), on every "
            "interface from the same saved settings; the settings update action changes it. A held "
            "carry does not stop the removal: the other copy is still removed, and nothing is "
            "written to the kept copy."
        ),
        options=(
            on(
                "The carry is held back when the carried album's album artist is Various "
                "Artists (also Various or VA), its release type is a compilation where the tool "
                "knows it (the MusicBrainz release type the reviewed write recorded, or the "
                "MusicBrainz secondary type of the approved release; no live lookup), or the "
                "album belongs to a recognized DJ, promo or compilation series (Promo Only, Now "
                "That's What I Call..., Billboard, Hits of the 50s-90s or of 19xx, Totally Hits, "
                "Kidz Bop, Ministry of Sound, Top of the Pops, Jukebox Hits, Dance Mix USA, a DJ "
                "or continuous mix). Exception: when the kept copy's own tags are a compilation "
                "too and the values come from an explicit reviewer approval (a manual Review "
                "decision or Verified correct as is; not Full Auto, not an earlier carry), they "
                "are carried. The desktop says Reviewed tags NOT "
                "carried and counts the held carries."
            ),
            off(
                "Every carry is written: the kept copy receives the removed copy's reviewed "
                "values, a compilation album included."
            ),
        ),
        default=(
            "On: a reviewed compilation album is rarely the album a kept copy should receive. "
            'Without it, a removal that keeps "Simon & Garfunkel - Mrs Robinson (Columbia).mp3" '
            'carries the removed copy\'s reviewed album onto it, "Movie Romance" (2002), a '
            'compilation, and Enrique Iglesias\' "Hero" can receive "Promo Only: Mainstream '
            'Radio, September 2001".'
        ),
        interactions=(
            "Works only while Duplicate copies: reviewed tags is on. A held carry is not "
            "the kept copy's album for Duplicate copies: albums: under Copies of one "
            "album only, a compilation copy and a kept copy on another album are on "
            "different albums again and not removed. Bound into a removal's confirmation."
        ),
        when_to_change=(
            "Turn it off only if the reviewed compilation albums are the albums you want on the "
            "kept copies. Otherwise keep it on and review a kept copy the removal names to give "
            "it its own album."
        ),
        safety=(
            "Holding back writes nothing to the kept copy. The removal still needs its preview "
            "and confirmation (which name the held carries), and the removed copy, with its "
            "reviewed tags, goes to the Recycle Bin or the recovery folder, never deleted "
            "permanently."
        ),
        example=(
            "If the removed file's reviewed album is a compilation, this option retains the "
            "album credit already on the kept file."
        ),
    ),
    "duplicate_copies_max_hashed_gb": SettingDetails(
        decides=(
            "The most audio one duplicate comparison reads in full, in GiB. It compares the "
            "whole-file SHA-256 and the audio payload digest without tags. Each "
            "call has its own budget: an audit page, the whole-library report, and the new "
            "audit a removal preview or execute runs on the named files. Only files whose "
            "container family, bit rate, sample rate, channel count and duration (within 0.5 s) "
            "allow identical audio are read, an MP3 only when another file has exactly its audio "
            "length. Every interface (desktop Library > Duplicates, CLI, HTTP API, MCP) reads "
            "the same saved value; the settings update action changes it."
        ),
        options=(
            level(
                "1-999 GiB",
                "The reading stops sooner: once the budget is used up, files not yet read cannot "
                "be proven identical audio. Only groups that need that proof are affected: they "
                "can still be proven by a stored fingerprint or a reviewed recording; otherwise "
                "they are listed `unproven` and never removed.",
            ),
            level(
                "1,000 GiB (default)",
                "Covers the whole-library report of a library of about 1 TB (which reads about "
                "370 GB in full) with room to spare.",
            ),
            level(
                "1,001-4,096 GiB (maximum)",
                "Room for a larger library's report; reading takes longer, and more identical "
                "copies are proven.",
            ),
        ),
        default=(
            "1,000 GiB: a whole-library report of a library of about 1 TB reads about 370 GB of "
            "audio in full, so the default leaves room to spare. Each audit result's "
            "`hashing` block shows the limit, the amount read and `files_over_budget`."
        ),
        interactions=(
            "The budget limits only identical-audio proof; fingerprint and recording "
            "proofs come from the database and read nothing. With Duplicate copies: "
            "required proof at Identical audio only, an exhausted budget leaves "
            "unremovable groups a larger budget would prove. Bound into a removal's "
            "confirmation."
        ),
        when_to_change=(
            "Lower it to keep an audit of a slow network share short; raise it when an audit's "
            "`hashing` block shows `files_over_budget` and you want those copies compared."
        ),
        safety=(
            "Whatever the budget, the audit only reads files and never writes them, and a file "
            "not compared is never removed on a guess. Removals still need their preview and "
            "confirmation and never delete permanently."
        ),
        example=(
            "With a one-GiB cap, the audit can report groups beyond that reading budget as "
            "unproven when they need identical-audio proof."
        ),
    ),
    "duplicate_copies_album_scope": SettingDetails(
        decides=(
            "Whether a removal may remove copies that sit on different albums. Copies are "
            "on one album when they are all in one folder, or when their album titles "
            "agree (case, typography and bracketed labels left out; an empty album title "
            "never agrees). Read by the duplicate comparison (a group across albums is "
            "marked on different albums) and the duplicate removal preview and "
            "confirmation, on every interface (desktop Library > Duplicates, CLI, HTTP "
            "API, MCP) from the same saved settings; the settings update action changes it."
        ),
        options=(
            choice(
                "same_album",
                "Copies of one album only",
                (
                    "A group whose copies are on different albums is listed with on different "
                    "albums and not removed: a compilation's copy of an album track stays "
                    "with its compilation. A kept copy that receives a carried album counts "
                    "with that album; a held-back compilation carry does not. Under Retain "
                    "full albums each removed copy must be on the album of the copy it is "
                    "removed for."
                ),
            ),
            choice(
                "any_album",
                "Copies on any album (compilations too)",
                "Groups across albums are removable too: a compilation's (or another album's) "
                "copy of a track is removed for the kept copy elsewhere, and that album loses "
                "the track. With Retain full albums on, a copy in a whole album is still never "
                "removed for a loose copy, and a whole album is removed only whole, when every "
                "one of its tracks has a proven copy in the kept album.",
            ),
        ),
        default=(
            "Copies of one album only, so albums and compilations keep their tracks: a proven "
            "group whose copies are on different albums stays as it is."
        ),
        interactions=(
            "Duplicate copies: reviewed tags can put a kept copy on the removed copy's "
            "album; Duplicate copies: compilation albums keeps a held compilation carry "
            "from doing so. Under Duplicate copies: retain full albums a group refused as "
            "on different albums keeps its whole album. Bound "
            "into a removal's confirmation."
        ),
        when_to_change=(
            "Choose any album only when you want one copy of each recording across albums and "
            "compilations; preview a small selection first, since albums then lose tracks."
        ),
        safety=(
            "Either value removes only proven copies of one recording; the audit only reads, "
            "and removals need their preview and confirmation and go to the Recycle Bin or "
            "the recovery folder, never deleted permanently, with their Plex playlist "
            "entries following the kept copy."
        ),
        example=(
            "With Copies of one album only, a studio album's track and its matching compilation "
            "copy stay outside the same removal scope."
        ),
    ),
    "duplicate_copies_playlist_target": SettingDetails(
        decides=(
            "When a FLAC and a 320 kbps MP3 are kept and a 128 kbps one removed, its playlist "
            "entry goes to the FLAC by default, or to the 320 kbps MP3 under the other two. A "
            "removal can keep two copies of a song (the best lossless and the best lossy copy, "
            "Duplicate copies: formats), and a whole album's copy can stay beside a better loose "
            "copy. Read by every removal path, the confirmed duplicate removal, the planned "
            "batches (the confirmed duplicate removal batches), the re-audit's swaps (the "
            "confirmed re-audit of past removals) and whole albums removed whole, through the "
            "playlist carry; and by the repair of playlist entries left by duplicate removals for "
            "the entries past removals left. Each removal journals the copy it chose and every "
            "copy it kept."
        ),
        options=(
            choice(
                "lossless",
                "The best lossless copy",
                "The entry goes to the best retained lossless copy (FLAC, WAV, AIFF, APE, ALAC, "
                "WMA Lossless; the quality model's highest; the copy the removal named for this "
                "copy wins within the class, so an album rule's choice stands), else to the copy "
                "it was removed in favour of.",
            ),
            choice(
                "lossy",
                "The best lossy copy (smaller)",
                "The entry goes to the best retained lossy copy (MP3, AAC, Ogg Vorbis, WMA, "
                "MP2), the smaller file that plays everywhere, else to the copy it was removed "
                "in favour of.",
            ),
            choice(
                "same_class",
                "The copy of its own format class",
                "The entry goes to the retained copy of the removed copy's own class (a removed "
                "MP3 to the kept MP3, a removed FLAC to the kept FLAC).",
            ),
        ),
        default=(
            "The best lossless copy: a removal repairs every playlist that points to a removed "
            "duplicate by pointing it to a retained version, the highest-quality (lossless) one "
            "by default, while the smaller lossy version remains a choice."
        ),
        example=(
            "A song has a FLAC copy, a 320 kbps MP3 and a 128 kbps MP3, and a playlist holds the "
            "128 kbps MP3. The removal keeps the FLAC and the 320 kbps MP3 and removes the "
            "128 kbps MP3: with The best lossless copy its entry points to the FLAC; with The "
            "best lossy copy and with The copy of its own format class, to the 320 kbps MP3."
        ),
        interactions=(
            "Plex playlists must be on for a removal to carry entries at all. The value "
            "is bound into the removal's confirmation. A playlist that already holds the "
            "chosen copy never gets a second entry (the stale entry is removed). "
            "Duplicate copies: formats Keep one copy leaves one retained copy, so every "
            "choice points there."
        ),
        when_to_change=(
            "Choose The best lossy copy when your playlists play on devices or players that "
            "cannot play lossless files; The copy of its own format class to keep each entry in "
            "the format it had."
        ),
        safety=(
            "Only Plex playlists change (static ones; smart playlists are rules), never a "
            "media file. The carry is journaled, the "
            "repair of past removals is previewed, confirmation-gated, journaled per edit "
            "and undone by Undo playlist repairs; the position of an entry is kept."
        ),
    ),
    "duplicate_reaudit_skip_tie_break_swaps": SettingDetails(
        decides=(
            "When every quality factor (integrity, completeness, authenticity, resolution, bit "
            "rate, encoding, level, fingerprint) ties and the re-audit's swap would rest only on "
            "location priority, folder fit, reviewed tags, the standard name or the path, On "
            "leaves the group as it is and unlisted. Such a swap restores a copy no better than "
            "the one it replaces and removes the copy kept then: churn, a Plex re-sync and a "
            "restored file with raw tags for nothing. Whole albums removed whole are judged the "
            "same way (an album that ranks first only by location, folder fit, tags, standard "
            "names or path)."
        ),
        options=(
            on(
                "Leave them as they are: the group's verdict is decided by a tie-break, "
                "counted under removals left as they are, never restored or removed."
            ),
            off(
                "A removed copy that wins on a tie-break is swapped like one that wins on quality."
            ),
        ),
        default=(
            "On: a swap decided by a tie-break alone gains no quality and costs a restore, a "
            "removal and a Plex re-sync, and such swaps can be a large share of what a "
            "re-audit proposes."
        ),
        example=(
            "Paper Lanterns was removed from Device Backups\\F01 in favour of the copy in "
            "Albums because Albums came first in Duplicate copies: location priority; "
            "both copies are the same 192 kbps CBR encode without a decoder error. After "
            "Device Backups is moved ahead of Albums in the list, the re-audit would swap "
            "them (the removed copy now has the preferred location); with this setting on "
            "the group is decided by a tie-break and both stay where they are."
        ),
        interactions=(
            "The tie-break criteria are Duplicate copies: location priority (Duplicate "
            "copies: keep first under), Prefer fitting folders, the reviewed-tags status, "
            "the standard file name, the higher measured reach of lossless copies and the "
            "path. The value is bound into the re-audit's confirmation when it is not the "
            "default. Truncated final frames have their own setting (Duplicate re-audit: "
            "truncated final frames)."
        ),
        when_to_change=(
            "Turn it off after changing the location priority on purpose, to move every past "
            "removal to the newly preferred folders."
        ),
        safety=(
            "Off or on, the re-audit only restores through the recovery folder and "
            "removes through the duplicates removal (preview, confirmation, recovery, "
            "Plex sync); Undo duplicate removal with run ID reverses the swap."
        ),
    ),
    "duplicate_reaudit_skip_truncated_frame_only": SettingDetails(
        decides=(
            "When on, a past removal whose removed copy now wins only on the kept copy's truncated "
            "final frame stays as it is, counted as skipped; off, the re-audit swaps it. The "
            "re-audit ranks the group once more with every truncated final frame counted as "
            "repaired, as the tool repairs it on its next write of the file (Truncated final MP3 "
            "frame repair); when the copy kept then still ranks first, the swap is churn. Whole "
            "albums removed whole are judged the same way."
        ),
        options=(
            on(
                "Leave them as they are: the group's verdict is decided by a truncated "
                "final frame, counted under removals left as they are, never restored or "
                "removed."
            ),
            off(
                "A removed copy that wins because the kept copy's last frame is truncated is "
                "swapped."
            ),
        ),
        default=(
            "On: the next write of the kept copy repairs a truncated final frame anyway, so a "
            "swap that rests on one is churn, and such swaps can be a large share of what a "
            "re-audit proposes."
        ),
        example=(
            "The copy of Paper Lanterns kept in Albums ends with a truncated final frame "
            "(a few milliseconds cut by an old ripper); the removed copy in Device "
            "Backups is otherwise the same encode. The detailed model ranks the removed "
            "copy first on the integrity verdict, but counted as repaired the kept copy "
            "ranks first again: with this setting on the group is decided by a truncated "
            "final frame and nothing moves."
        ),
        interactions=(
            "Only the integrity verdict repairable counts as a truncated final frame, and "
            "only while Truncated final MP3 frame is repair (otherwise a write never "
            "repairs it and the swap is no churn); a damaged copy, decoder errors "
            "elsewhere or missing audio still decide. The value is bound into the "
            "re-audit's confirmation when it is not the default. Tie-breaks have their "
            "own setting (Duplicate re-audit: tie-break swaps)."
        ),
        when_to_change=(
            "Turn it off when you prefer a copy that needs no repair at all, for example before "
            "an export that copies files without writing them."
        ),
        safety=(
            "Off or on, the re-audit only restores through the recovery folder and "
            "removes through the duplicates removal; Undo duplicate removal with the "
            "re-audit's run id undoes a swap. A restored copy that came back with its raw "
            "tags is listed under copies that need research in the execute's result."
        ),
    ),
    # A duplicate is removed only when its fingerprints agree.
    "duplicate_copies_recording_proof": SettingDetails(
        decides=(
            "Whether two files that carry the same reviewed MusicBrainz recording (title, primary "
            "artist and duration agreeing) are proven copies by that alone, or only when their "
            "Chromaprint fingerprints agree too. A shared recording id can be wrong: a "
            "re-recording, a live take or another mix filed under the album's recording."
        ),
        options=(
            choice(
                "fingerprints_agree",
                "The fingerprints must agree too",
                (
                    "The two files' fingerprints (stored, else measured in memory under "
                    "Duplicate copies: matching fingerprints) must match within the match "
                    "rate, or every stretch of the music must match (the segmented "
                    "comparison). Fingerprints that differ keep the files apart "
                    "(including the same take in another mix); "
                    "without fingerprints the files are listed unproven (recording still "
                    "needs fingerprint proof) until they are fingerprinted."
                ),
            ),
            choice(
                "recording_id",
                "The reviewed recording alone",
                "The shared recording id proves the files copies, as before; nothing is compared.",
            ),
        ),
        default=(
            "The fingerprints must agree too: a duplicate is never removed unless its audio "
            "proves it. Past removals proven by the recording alone included another recording "
            "of the song whose fingerprints differed in 30-47 % of their bits."
        ),
        example=(
            "Two Teen Angel files carry the same reviewed recording, but their fingerprints "
            "differ in 44 % of their bits: another recording. They are kept apart."
        ),
        interactions=(
            "Read with Duplicate copies: matching fingerprints (off: recording ids can no "
            "longer prove copies), Duplicate copies: same take, another mix and Duplicate "
            "copies: required proof. The re-audit of past removals compares each "
            "removal's fingerprints again under it."
        ),
        when_to_change=(
            "Choose The reviewed recording alone only for a library without fingerprints, where "
            "you accept the risk."
        ),
        safety=(
            "The proof only decides which files are grouped; a removal still needs its "
            "preview and confirmation and goes to the recovery folder, and Undo duplicate "
            "removal brings a run back."
        ),
    ),
    "duplicate_copies_other_mix": SettingDetails(
        decides=(
            "What the windowed fingerprint comparison's verdict 'the same take in another mix' "
            "means: every stretch of about 15 seconds close but few matching, at one steady "
            "offset (a remaster with another balance, a mono or stereo mix, another edit's EQ)."
        ),
        options=(
            choice(
                "different_recording",
                "Another recording",
                "The files are kept apart, never removed as copies of each other.",
            ),
            choice(
                "same_recording",
                "The same recording",
                "The segmented comparison may prove them copies when its median stretch matches.",
            ),
        ),
        default=(
            "Another recording: a different mix is different audio, and nine past removals of the "
            "same take in another mix lost that mix."
        ),
        interactions=(
            "Read by the recording proof (Duplicate copies: recording proof) and the "
            "re-audit's proof checks."
        ),
        when_to_change=(
            "Choose The same recording if you keep only one mix of each take and want the others "
            "removable."
        ),
        safety=(
            "Only decides whether files are grouped; nothing is removed without a preview, a "
            "confirmation and the recovery folder."
        ),
        example=(
            "A stereo mix and a mono mix can be the same recorded take. Choose Another "
            "recording to keep them as separate copies."
        ),
    ),
    "duplicate_copies_sound_workshop": SettingDetails(
        decides=(
            "The Sound workshop makes copies on purpose: MP3s for the car, a FLAC of an old MP3, "
            "a version with an even loudness. This decides whether Duplicates counts them as "
            "duplicates of the song they were made from. It is read wherever copies are "
            "suggested or removed: Duplicates, look-alikes, Full Auto and the interfaces."
        ),
        options=(
            choice(
                "leave_alone",
                "Leave them alone, but show them",
                "Your copy is shown beside its song and never ticked for removal by itself. You "
                "can tick it yourself.",
            ),
            choice(
                "like_any_other",
                "Treat them like any other duplicate",
                "The usual rules decide which copy stays. An enhanced copy, or one made from a "
                "lossy song, never ranks above its original.",
            ),
        ),
        default="Leave them alone, but show them: you made these copies because you want them.",
        interactions=(
            "It counts only while the original, or another copy that isn't yours, is still "
            "there. Which of two copies is better follows Audio quality, as for every other "
            "duplicate."
        ),
        when_to_change=(
            "Choose the other one when you made copies inside your Library that you no longer "
            "need and want to clear away together."
        ),
        safety=(
            "Every removal still needs its own preview and confirmation and keeps a backup. A "
            "copy you remove is not made again by a saved recipe."
        ),
        example=(
            "You made MP3 copies of 200 FLAC albums. By default Duplicates shows them as your "
            "copies and leaves them; with the other choice they are suggested for removal."
        ),
    ),
    "duplicate_copies_video_tracks": SettingDetails(
        decides=(
            "Under Leave out, an MP4 or M4A music video is never grouped, ranked, removed or "
            "swapped; Include compares it like any other file. A Matroska or WebM music video "
            "(.mkv, .webm) stays out under both: BeatNeat reads it and never removes or "
            "changes it. A music video saved as "
            "an MP4 or M4A file often has the same sound, title and length as the song, so "
            "Duplicates could group it with the song, rank the two, and offer one of them for "
            "removal. This setting is read by every comparison and removal of copies: Compare "
            "in Duplicates, the background server's comparison, removals of a saved pattern, "
            "batch removals, the fingerprint look-alikes view, the re-audit of past removals, "
            "and the duplicate removal Full Auto suggests."
        ),
        options=(
            choice(
                "leave_out",
                "Leave out",
                "A file with a video track is never put in a group, ranked, kept as the best "
                "copy, removed or swapped. It stays in Library, and its tags stay writable as "
                "before. Duplicates says how many files it left out, and the Library's State "
                "filter With a video track lists them. A removal that names one refuses it and "
                "says why, and the re-audit of past removals leaves a removal with such a copy "
                "as it is.",
            ),
            choice(
                "include",
                "Include",
                "Files with a video track are compared like any other file, as they used to be: "
                "a music video and its song can be grouped, and the copy ranked lower can be "
                "removed. A Matroska or WebM file with a video track still stays out, and "
                "Duplicates says how many it left out.",
            ),
        ),
        default=(
            "Leave out: a video is not a copy of a song, even when it sounds the same, and "
            "removing either one would lose something the other doesn't have."
        ),
        example=(
            "Your library has Take On Me.mp3 and Take On Me.m4a, a music video downloaded "
            "with the same sound. With Leave out, Duplicates shows no group for them and says "
            "1 file with a video track was left out. With Include, they are one group, and "
            "the lower-ranked copy can be removed."
        ),
        interactions=(
            "Comes before every other Duplicates setting: a file left out is never weighed by "
            "the proof, quality or album rules. Finding a video track reads only the file's "
            "list of tracks (a few small reads, never the audio), once for each version of "
            "the file; the result is remembered, and a changed file is read again. The "
            "integrity check's note that a file holds a video track counts too."
        ),
        when_to_change=(
            "Choose Include only if you keep music videos as copies of songs and want "
            "Duplicates to remove one of the two."
        ),
        safety=(
            "Only decides which files are compared. Nothing is removed without a preview and "
            "your confirmation, removed files go to the recovery folder, and past removals are "
            "never changed by this setting; restoring one is up to you."
        ),
    ),
    "duplicate_reaudit_confirm_review": SettingDetails(
        decides="Use one confirmation to record the reviewed swaps and carry them out.",
        options=(
            on("Preview selected swap proposals and confirm their exact changes in one step."),
            off("Approve proposals separately before you preview and carry them out."),
        ),
        default="On, so one preview confirms the selected changes.",
        interactions="Works with the approved proposals policy in Past removals.",
        example="Select three pending swaps, inspect their preview, and confirm all three.",
        when_to_change="Turn this off to approve swaps before handing them to another reviewer.",
        safety="Approval is recorded only for proposals whose saved evidence still matches.",
    ),
    "duplicate_reaudit_execute": SettingDetails(
        decides=(
            "How the re-audit of past duplicate removals carries out its swaps: only after each "
            "swap was reviewed, or for every swap of a confirmed preview page."
        ),
        options=(
            choice(
                "approved_proposals",
                "Review each swap first",
                (
                    "Find swaps records each swap (restore a removed copy, recycle the copy "
                    "kept then, keep both, or restore another recording) as a proposal with "
                    "the kept and recycled copies and their quality; the swap decision in "
                    "Past removals to review approves or rejects it; the confirmed re-audit "
                    "of past removals carries out only approved proposals whose plan is "
                    "unchanged."
                ),
            ),
            choice(
                "confirmed_page",
                "Carry out a confirmed preview page",
                "The execute carries out every actionable group of the preview whose "
                "confirmation it names.",
            ),
        ),
        default=(
            "Review each swap first: a swap restores and recycles files months after the "
            "removal, so each one is looked at before anything changes."
        ),
        interactions=(
            "The proposals live in the database; proposing again "
            "keeps the decisions of unchanged swaps and marks those no longer actionable stale."
        ),
        when_to_change="Choose Carry out a confirmed preview page for a scripted run you checked.",
        safety=(
            "Either way the execute restores through the recovery folder and "
            "removes through the duplicates removal; Undo duplicate removal with its run "
            "id undoes it."
        ),
        example=(
            "When you choose Review each swap first, the Past removals list waits for your swap "
            "decision before a confirmed batch can act on it."
        ),
    ),
    "duplicate_reaudit_use_backup_copies": SettingDetails(
        decides=(
            "Nothing happens until mirror folders are set; then an exact copy can be restored "
            "and, by default, a differing original at the same place can become a From your "
            "backup proposal awaiting approval."
        ),
        options=(
            choice(
                "exact_and_originals",
                "Exact copies, and originals to judge (proposals need approval)",
                "An exact copy is used as below. A file at the same place that isn't exact (often "
                "the original before BeatNeat retagged it) stands in for the removed copy's "
                "audio. It is read and measured like a recovery copy, without changing it, and "
                "judged only when it looks like the removed file: its length within the "
                "duplicate length tolerance and, when the removed copy's fingerprint is stored, "
                "the same recording. A different recording, or clearly better audio, becomes a "
                "proposal labelled From your backup, with its older tags; tags researched after "
                "restore. Equal or worse audio makes no proposal.",
            ),
            choice(
                "exact_only",
                "Only exact copies",
                "The re-audit looks at the same place in each mirror folder and uses a backup copy "
                "only when it is provably the removed file: the size and SHA-256 recorded when it "
                "was removed match, or, when no SHA-256 was recorded, the size and the fingerprint "
                "match. Its swap says Restores from the backup copy in that mirror folder. Any "
                "other file there is reported as not proven and not used.",
            ),
            choice(
                "off",
                "Off",
                "Only the recovery folder is used; a removal whose copy is gone is left as it is.",
            ),
        ),
        default=(
            "Exact copies, and originals to judge. Nothing happens until mirror folders are set, "
            "backup copies are only read, and nothing is restored until you approve a proposal."
        ),
        example=(
            "A copy removed in October was later cleared from the recovery folder. The backup "
            "drive holds D:\\Backup\\Music\\Artist\\Album\\Teen Angel.mp3, the same "
            "recording at a higher bit rate but with the tags it had before it was retagged. The "
            "re-audit proposes bringing it back in place of the lower-quality copy kept then. "
            "Once approved, it is restored with its older tags and researched, and its tag "
            "proposals arrive in Review."
        ),
        interactions=(
            "Reads the mirror folders of Compare with backup copies, or the genre repair's mirror "
            "folders when that is empty. The audio-quality analysis of the past removals measures "
            "the backup copies too, and the re-audit remembers what it measured, so later passes "
            "move on. Proposals follow Duplicate re-audit: swaps. For a backup original a win by "
            "a tie-break alone never makes a proposal, whatever Duplicate re-audit: tie-break "
            "swaps says, and a whole album removed whole is judged from exact copies only."
        ),
        when_to_change=(
            "Choose Only exact copies if your backups hold older edits you never want judged, or "
            "Off while a backup drive is being rebuilt."
        ),
        safety=(
            "Backup copies are never moved or changed. An approval is bound to the backup file's "
            "size, modification time and SHA-256, and is refused if the file changed since. A "
            "restore copies the file into the library, checks its SHA-256 after copying and "
            "replaces nothing. A restored original keeps its older tags: no tag is written, the "
            "reviewed tags of the copy it replaces aren't carried onto it, and it is identified "
            "and researched like any changed file. Undo of the swap moves it to the recovery "
            "folder."
        ),
    ),
}
