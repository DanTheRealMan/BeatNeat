"""Explanation of the library statistics history row (Settings > Library).

How long the library statistics snapshots are kept (``application/library_statistics.py``): the
history Home's charts and the Analytics workspace read.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

DETAILS: dict[str, SettingDetails] = {
    "library_statistics_retention": SettingDetails(
        decides=(
            "How long BeatNeat keeps the snapshots of the Library's statistics it records "
            "for the charts of how the Library changes over time: track, album and artist "
            "counts, size and playing time, file formats, bit rates, song lengths, genres, "
            "years and decades, identification, covers, proposals, duplicates outstanding and "
            "the changes applied (tag writes, moves and renames, covers, removals, restores "
            "and undos). The process that writes the database takes a snapshot the first time "
            "each day, after a completed scan, once a burst of applied changes has been quiet "
            "for five minutes, and on request (statistics snapshots take); after each one the "
            "older snapshots are thinned as chosen here. statistics snapshots list, "
            "statistics snapshots details and statistics trend read them."
        ),
        options=(
            choice(
                "standard",
                "Standard · Recommended",
                "Every snapshot is kept for 90 days, then the last snapshot of each day up to two "
                "years, then the last one of each week.",
            ),
            choice(
                "compact",
                "Compact",
                "Every snapshot is kept for 30 days, then the last snapshot of each day up to a "
                "year, then the last one of each week.",
            ),
            choice(
                "keep_all",
                "Keep every snapshot",
                "No snapshot is removed. Each one is about 5 to 10 KB, so a few a day add a few "
                "megabytes to the database each year.",
            ),
        ),
        default=(
            "Standard: the recent months keep every snapshot for detailed charts, the last two "
            "years keep a figure for each day, and older history keeps one for each week, so a "
            "chart of many years stays possible while the database stays small (about a "
            "thousand snapshots after several years)."
        ),
        example=(
            "A library scanned and edited every day gets about three snapshots a day (the daily "
            "one, one after the scan and one after the applied changes). After 90 days Standard "
            "keeps the last snapshot of each of those days, and after two years the last one of "
            "each week, so a five-year chart of the track count still has a point for every "
            "week."
        ),
        interactions=(
            "Thinning runs after each snapshot and keeps the cumulative change totals intact: "
            "the changes between any two kept snapshots are the difference of their totals. "
            "Snapshots live only in the local database; a database backup carries them, and "
            "the database prune (Pruning the database) never removes them."
        ),
        when_to_change=(
            "Choose Compact to keep the database smallest, or Keep every snapshot to keep the "
            "full detail of every day for later analysis."
        ),
        safety=(
            "Only statistics rows are removed: no media file, tag, journal, Activity entry or "
            "Undo is ever touched, and no snapshot is taken or removed by a process that does "
            "not hold the database writer lease. The statistics never leave this computer."
        ),
    ),
}
