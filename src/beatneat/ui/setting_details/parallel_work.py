"""Explanation of the worker-process rows (Settings > Library and scanning > Folders and
scanning, 0.8.35).

Per-item Python work runs in worker processes (``application/parallel_work``): the content-class
audit's classification of every track, and the tag parse of each file a scan reads. Python runs
one thread at a time per process, so threads use one core for such work and make the window and
the automation server wait for their turn; worker processes use several cores and leave the
program's own process free. Both settings describe this computer (machine-local).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, level

DETAILS: dict[str, SettingDetails] = {
    "worker_processes": SettingDetails(
        decides=(
            "Automatic uses the physical cores minus two, fewer when memory is short: 14 workers "
            "on a 16-core computer, where a content-class audit of 146,000 tracks took 17 s "
            "instead of 68 s on one core. The workers also decode the write journals the Tools "
            "audits read (credits, comment frames, release IDs, stale frames, duplicates), read "
            "the whole Review queue on a large library, and run the cover facts read and the "
            "audio-quality analysis. Each worker is a separate process at below-normal priority: "
            "it starts at the first such job, is kept for the next one, and ends when the window "
            "or the background server closes. Writes never run in a worker: the results come back "
            "in order and are written by the program itself."
        ),
        options=(
            level(
                "Automatic (0, default)",
                "The physical processor cores minus two (left to the window, the server and "
                "the database), fewer when free memory is short (each worker holds about 75 MB "
                "of the program's code once it has started).",
            ),
            level(
                "1 process",
                "No worker processes: the work runs in the program's own process, on one core.",
            ),
            level(
                "2-32 processes",
                "Exactly this many workers (more than the cores only adds waiting).",
            ),
        ),
        default=(
            "Automatic: on a 16-core computer 14 workers. Measured on a 146,000-track library: "
            "the content-class audit took 68 s on one core and 17 s with 14 workers, and the "
            "background server answered its health check in 2 ms (median) instead of 76 ms "
            "while it ran."
        ),
        example=(
            "A computer with 8 cores and plenty of memory uses 6 workers; one with 4 cores uses "
            "2. Setting 1 on a laptop keeps every audit on one core and the fans quiet."
        ),
        interactions=(
            "Network share: files read at once bounds the workers that read files from the "
            "network share. Audio analysis: files at once (the audio-quality analysis) and "
            "Cover facts: files read at once (the cover facts read) say how many of these "
            "workers their work uses at once; Missing fingerprints: fpcalc processes starts "
            "its own fpcalc processes."
        ),
        when_to_change=(
            "Lower it when other programs need the processor while the library is audited or "
            "scanned, or on a computer with little memory; leave Automatic otherwise."
        ),
        safety=(
            "Only how the work is shared changes: every result is the one the program's own "
            "process would compute, in the same order, and a worker that cannot start or stops "
            "leaves its work to the program itself."
        ),
    ),
    "nas_read_lanes": SettingDetails(
        decides=(
            "A scan's tag reads and the content-class audit's audio measurements fall under this "
            "limit, and on a gigabit share tag-sized reads rose from 67 files a second singly to "
            "208 at the default 8. The limit covers all work that reads one file per item in "
            "worker processes, including the sizes and dates a scan reads ahead of the tags. At "
            "most Worker processes files are read at once whatever the value. A scan also lists "
            "this many folders ahead of its walk, and the search for the playlists that name a "
            "moving file checks this many folders at once."
        ),
        options=(
            level("1 file", "One read at a time: the gentlest on the share, the slowest."),
            level(
                "8 files (default)",
                "The measured knee of a gigabit share: tag-sized reads went from 67 files a "
                "second with one at a time to 208 with eight; sixteen added only 18 %.",
            ),
            level(
                "9-32 files",
                "For a faster link or a local disk; a gigabit link is full at about 110 MB/s "
                "whatever the count.",
            ),
        ),
        default=(
            "8: measured on a gigabit share (a QNAP NAS): reads of 256 KB scaled up to about 8 "
            "at once, reads of 4 MB filled the link at 4, and fpcalc was fastest at 8."
        ),
        example=(
            "A first scan of 30,000 new files reads eight files' tags at once while the "
            "program records the files in order; a rescan reads eight files' sizes and dates "
            "at once."
        ),
        interactions=(
            "Scans, playlist searches, duplicate analysis, Full decode and conversions on a "
            "share draw from the same allowance in this program. Compare workloads shows "
            "Quiet, Balanced and Fast alongside your own limits before you save."
        ),
        when_to_change=(
            "Lower it when the share is busy or slow (Wi-Fi, a USB disk behind a router); raise "
            "it for a 10-gigabit link or a local disk."
        ),
        safety="The files are only read; nothing is written next to them.",
    ),
}
