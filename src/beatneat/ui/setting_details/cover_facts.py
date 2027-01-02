"""Explanation of the cover facts rows (Settings > Covers and art > Cover checks).

The cover facts (``application/cover_fact_reader.py``, the ``cover_facts`` table) say what each
track's embedded picture is, for the Albums view's Small cover and Mixed covers: how many files
the Read cover facts job reads at once, whether a scan records them from the tag it loads
anyway, and (0.8.15) whether the facts a write left stale are read again right after it.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

DETAILS: dict[str, SettingDetails] = {
    "cover_facts_read_workers": SettingDetails(
        decides=(
            "At the default 2, one picture decodes while the next tag is fetched over the share, "
            "so a 148,000-file library is read in roughly an hour, once, and later only new and "
            "changed files. The job reads each Library file's tag picture (never the audio) to "
            "learn its size, type, SHA-256 and difference hash, so the Albums view can show Small "
            "cover and Mixed covers. A call's `workers` overrides it."
        ),
        options=(
            level("1 file", "One read at a time: the gentlest on a network share, the slowest."),
            level(
                "2 files (default)",
                "Two reads overlap: while one file's picture is decoded the next one is fetched.",
            ),
            level(
                "3-4 files",
                "More overlap on a fast share or a local disk; the share serves more requests at "
                "once while the job runs.",
            ),
        ),
        default=(
            "2: the job reads every file of the Library once (about 148,000 on a large library), "
            "so it stays gentle on the network share Plex also reads, while overlapping the "
            "share's answer with the picture's decode."
        ),
        example=(
            "A 1,000-pixel cover takes about 10 ms to decode and its tag about as long to fetch "
            "over the share; with two reads at once a library of 148,000 files is read in "
            "roughly an hour, once. After that only new and changed files are read."
        ),
        interactions=(
            "Each file is read in a worker process (at most Worker processes, Worker "
            "processes), so the window and the background server keep answering while the "
            "pictures are decoded; 1 reads in the program's own process. While a media write "
            "runs in the same process the job waits between files, whatever the value. With "
            "Cover facts during scans on, a scan records the facts of the files it inspects, "
            "so a later read has fewer files to read."
        ),
        when_to_change=(
            "Lower it to 1 when Plex or other programs share the network drive while the job "
            "runs; raise it on a fast local disk."
        ),
        safety=(
            "The job only reads: no file, tag or picture is ever changed, nothing is written "
            "next to a file, and a file that changes while it is read is not recorded."
        ),
    ),
    "cover_facts_at_scan": SettingDetails(
        decides=(
            "Whether a scan records the cover facts of each file it inspects (a new file, or "
            "one whose size or modification time changed), from the tag the inspection loads "
            "anyway: an MP3's front cover (its size from the image header, its SHA-256, and "
            'one decode for its difference hash), or "no picture" for a file without one. '
            "Other formats' pictures are left for the Read cover facts job."
        ),
        options=(
            choice(
                "record",
                "Record during scans · Recommended",
                "Each inspected MP3's cover facts are stored with the scan, so the Albums view "
                "knows a new file's cover without another read of the file.",
            ),
            choice(
                "off",
                "Leave for the Read cover facts job",
                "Scans record no cover facts; new and changed files wait for the next Read cover "
                "facts job.",
            ),
        ),
        default=(
            "Record: the file is already read, so only the picture's decode is added (about 3 ms "
            "for a 600-pixel cover, 7 ms for 1,000 pixels and 70 ms for 3,000 pixels), and the "
            "separate read of that file over the share is saved."
        ),
        example=(
            "An album of 12 new MP3s is scanned: with Record the Albums view shows at once "
            "whether their covers are small or mixed; with Off it says covers were read for 0 of "
            "12 tracks until the Read cover facts job runs."
        ),
        interactions=(
            "Cover facts: files read at once sets how the separate job reads the files a scan "
            "did not record (FLAC, M4A and other formats, and files scanned with this off). "
            "After a scan, BeatNeat reads the rest when idle. It waits on battery power or "
            "during a full-screen game. You can also choose Read the rest now in Folder artwork."
        ),
        when_to_change=(
            "Choose Off when scans must be as fast as possible, for example a first scan of a "
            "very large library whose covers are 3,000 pixels."
        ),
        safety=(
            "A scan stays read-only for media either way: the picture is decoded in memory, "
            "never written, and an unreadable picture never stops a scan."
        ),
    ),
    "cover_facts_at_write": SettingDetails(
        decides=(
            "Whether the cover facts of the Library files a write changed are read again right "
            "after the write. Every write that changes a file (Review, Full Auto, batch writes, "
            "the tools, conversions, Undo, restores) gives it a new size or modification time, so "
            "its cover facts no longer describe it: they are kept, marked as changed since they "
            "were read, and the Albums view's Small cover and Mixed covers leave the track out "
            "until they are read again."
        ),
        options=(
            choice(
                "record",
                "Read again after each write · Recommended",
                "Once the write has finished, the changed files' tag pictures are read in the "
                "background (one decode each), so Small cover and Mixed covers stay current.",
            ),
            choice(
                "skip",
                "Leave for the Read cover facts job",
                "Written files keep cover facts marked as changed; the Read cover facts job reads "
                "them, with the files not read yet.",
            ),
        ),
        default=(
            "Read again: a write already reads and verifies the files it changes, so reading each "
            "one's tag picture once more adds about the time of a scan of those files, after the "
            "write's own result is reported."
        ),
        example=(
            "A cover is written into an album of 12 tracks: with Read again the Albums view shows "
            "its new cover's size a moment later; with Leave it says 12 tracks changed since "
            "their cover facts were read until the Read cover facts job runs."
        ),
        interactions=(
            "The read uses Cover facts: files read at once reads at once and waits while "
            "another write of the same window or server runs. Only a window or server that "
            "may write the database reads (the writer lease, outside Safe Mode). A scan that "
            "finds a file changed marks its facts the same way; Cover facts during scans "
            "records new facts during the scan, and this read takes the rest after the next "
            "write."
        ),
        when_to_change=(
            "Choose Leave when the network share must stay quiet right after large write batches "
            "and the cover facts can wait for a later Read cover facts job."
        ),
        safety=(
            "It only reads tag pictures: no file, tag or picture is changed, nothing is written "
            "next to a file, and it never delays or fails the write it follows. A file that "
            "changes while it is read is not recorded."
        ),
    ),
}
