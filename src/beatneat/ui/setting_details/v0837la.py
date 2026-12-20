"""Explanations of the 0.8.37 part LA rows: punctuation research adds, hidden folders, and the
Plex scan of the folders moved files left."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, off, on

DETAILS: dict[str, SettingDetails] = {
    "research_punctuation": SettingDetails(
        decides=(
            "How a title or an album research spells with typographic marks is approved and "
            "written: a U+2010 hyphen, curly apostrophes and quotes, an en or em dash, a "
            "minus sign or the ellipsis character. Every route reads it the same way: a "
            "manual approval in Review, Bulk Apply, Full Auto, tranches, Approve and the "
            "other automation calls, and what Review shows as the proposal."
        ),
        options=(
            choice(
                "plain",
                "Plain marks · Recommended",
                "Each typographic mark research adds is written as its plain ASCII mark (a "
                "hyphen, a straight apostrophe or quote, three periods), unless the file's "
                "own value already uses that very mark. A proposal that differs only by its "
                "marks keeps the file's spelling; a corrected word is still written, with "
                "plain marks. Artist names keep following the Plex spelling (Artist name "
                "spelling); a reviewer's own values (Approve with my values) and a written "
                "twin's values are written exactly as given.",
            ),
            choice(
                "research_marks",
                "Research's marks",
                "A manual approval writes research's typographic marks; Full Auto's title check "
                "keeps the file's title when only the marks differ (the older behaviour), so the "
                "two routes can spell one title two ways.",
            ),
        ),
        default=(
            "Plain marks: a title is spelled one way whichever route "
            "writes it, and Plex never shows two albums that differ only by a hyphen."
        ),
        example=(
            'The file says "It\'s a Hard-Knock Life"; MusicBrainz names the recording '
            '"It\u2019s a Hard\u2010Knock Life". With Plain the approval keeps "It\'s a '
            "Hard-Knock Life\"; with Research's marks a manual approval writes the curly "
            "apostrophe and the U+2010 hyphen."
        ),
        interactions=(
            "Look-alike stand-ins (U+2024, U+2044 and the like) are always written as the real "
            "characters, whatever this says. The diacritics and title-styling rules keep the "
            "file's spelling first; this decides only the marks of what is written."
        ),
        when_to_change=(
            "Choose Research's marks only to keep the typographic marks MusicBrainz records on "
            "manual approvals."
        ),
        safety=(
            "Changes no file by itself: it decides the values an approval records; every write "
            "keeps its preview, backup, verification and Undo."
        ),
    ),
    "hidden_folders": SettingDetails(
        decides=(
            'What a write does with a file inside a folder whose name starts with "." (hidden '
            "on a NAS and to Plex) below the library root, when the write keeps the file's "
            "folder: Keep Current, a flat file-name format, a filename rename (rename), "
            "Review's Apply and Full Auto. The library root itself is never renamed."
        ),
        options=(
            choice(
                "keep",
                "Keep them · Recommended",
                "The file stays in its hidden folder, as BeatNeat never renames folders; only "
                "a hidden file name is made visible.",
            ),
            choice(
                "make_visible",
                "Make them visible",
                'The write moves the file into the folder\'s visible spelling, each leading "." '
                "written as U+2024 ONE DOT LEADER like a hidden file name; the visible folder is "
                "created when needed and the hidden folder is left in place. The move is part "
                "of the write, with its backup, verification and Undo.",
            ),
        ),
        default=(
            "Keep them: moving files between folders is a change you choose, so it "
            "is off until you turn it on."
        ),
        example=(
            "X:\\Audio\\.Archive\\Artist - Title.mp3 is approved with Keep Current. With Keep it "
            "stays there; with Move it becomes X:\\Audio\\\u2024Archive\\Artist - Title.mp3, "
            "which Plex lists."
        ),
        interactions=(
            "A library scan still skips hidden folders, so a file inside one is in the "
            "Library only when a library root lies inside the hidden folder or a scan names "
            "the file. The genre repair and the carry tools keep paths and never move a file "
            "for this setting. Over-long names follow Paths too long to write."
        ),
        when_to_change=(
            "Choose Move when another program hid folders of music and Plex should list them."
        ),
        safety=(
            "Never deletes or empties a folder; a taken visible name is never replaced (the "
            "write keeps the file where it is); every move is journaled and undoable."
        ),
    ),
    "plex_rescan_former_folders": SettingDetails(
        decides=(
            "After Apply, Bulk Apply or a filename rename, a requested scan of the former folder, "
            "such as Unsorted, keeps Plex from listing the moved file twice or keeping a playlist "
            "entry on the old path. The write's own Plex sync scans only the new folder, so Plex "
            "kept the old item, and its playlist entry, until another scan of the former folder."
        ),
        options=(
            on(
                "After the automatic sync, Plex scans each folder moved files left (a folder "
                "the sync already scanned is skipped); the scans are requested, not waited for. "
                'Plex drops the old item when the scan finishes (with its "Empty trash '
                'automatically after every scan" on).'
            ),
            off(
                "Only the new folders are scanned; the old item stays until Plex scans the "
                "former folder for another reason."
            ),
        ),
        default=(
            "On: one extra folder scan per moved folder, so Plex never lists a moved file twice "
            "or keeps a playlist entry pointing at the old path."
        ),
        example=(
            'Apply moves "X:\\Audio\\Unsorted\\Artist - Title.mp3" to "X:\\Audio\\Artist\\'
            'Album\\01 Title.mp3". The sync scans the Album folder; then Plex scans Unsorted, '
            "and the old item goes."
        ),
        interactions=(
            "Only with Plex integration and Update mode automatic. The playlist carry "
            "(Playlists) and the ratings carry (Ratings and plays) move the old item's "
            "entries and stars to the new one either way."
        ),
        when_to_change="Turn it off only when Plex scans its folders on its own right away.",
        safety="Changes no file; a scan is a read of the folder by Plex.",
    ),
}
