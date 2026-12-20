"""Explanations of Settings > Backups and recovery: how the database stores its large documents.

0.8.x (unreleased; part Z): the database keeps the history of every change, research results,
the provider cache and fingerprints; most of its size is a few kinds of large documents. They are
stored compressed, losslessly, and each fingerprint once (``db/compressed_text``); Make the
database smaller… converts what was stored before and schedules a smaller copy for the next start.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

DETAILS: dict[str, SettingDetails] = {
    "database_compression": SettingDetails(
        decides=(
            "How BeatNeat stores its largest records in its own database: the history of "
            "every file and cover change, research results, the provider cache, fingerprints and "
            "approved changes. With On, each record longer than half a kilobyte is stored "
            "compressed with the standard zlib method, and each file's fingerprint is kept once, "
            "in the fingerprint list, instead of twice. Compression is lossless: every record "
            "reads back exactly as it was written, character for character, so receipts, "
            "exports, Copy as text, reports, Undo and the automation results are unchanged. With "
            "Off, new records are stored as plain text. Records already stored read correctly "
            "either way, so you can switch at any time. The records stored before compression "
            "are converted by Make the database smaller…, not by this setting."
        ),
        options=(
            choice(
                "on",
                "On · Recommended",
                "New records are stored compressed and each fingerprint once: the largest kinds "
                "take a third to a fifth of their space. Reading a compressed record takes a few "
                "microseconds more, which does not show anywhere in the application.",
            ),
            choice(
                "off",
                "Off",
                "New records are stored as plain text, as they used to be. Make the database "
                "smaller… is unavailable while compression is off.",
            ),
        ),
        default=(
            "On: the database stays much smaller (about 45 % smaller for a large library), with "
            "nothing lost and no visible slowdown."
        ),
        example=(
            "Your database has grown to 21 GB, more than half of it change history, research "
            "results and the provider cache. With compression on, new history is stored at about "
            "a third of its size. Make the database smaller… converts the older records in a few "
            "short steps you can pause, then schedules the smaller copy: the next time BeatNeat "
            "starts with no other BeatNeat process running, it writes the copy, checks it and "
            "swaps it in."
        ),
        interactions=(
            "Make the database smaller… (beside the database size in Backups and recovery > "
            "Database size) converts the records stored before, then schedules the compaction "
            "for the next start. Database backups copy the database as it is stored; a restored "
            "backup reads the same either way."
        ),
        when_to_change=(
            "Leave it on. Turn it off only if another program you use reads BeatNeat's "
            "database directly and cannot read compressed records."
        ),
        safety=(
            "Compression never changes a record's meaning. Each record is decompressed and "
            "compared with the original before and after it is stored, the database itself "
            "refuses a change of a recorded history entry other than how it is stored, and a "
            "damaged compressed record is refused with an error, never read as something else."
        ),
    ),
}
