"""Settings > Library and scanning > Folders and scanning: the cover facts (below the statistics
history).

The cover facts (``application/cover_fact_reader.py``) say what each track's embedded picture is,
for the Albums view's Small cover and Mixed covers. The rows:

* Cover facts during scans (``cover_facts_at_scan``): whether a scan records them from the tag
  it loads anyway;
* Cover facts: files read at once (``cover_facts_read_workers``): the Read cover facts job's
  parallel reads;
* Cover facts after writes (``cover_facts_at_write``, 0.8.15): whether the facts a write left
  stale are read again right after it (Settings places it under Covers > Albums view, advanced).

The rows' info buttons and search text come from their settings-reference rows and their
informationals (``ui/setting_details/cover_facts.py``).
"""

from __future__ import annotations

from typing import Final

from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors

AT_SCAN_ROW: Final = "Cover facts during scans"
WORKERS_ROW: Final = "Cover facts: files read at once"
AT_WRITE_ROW: Final = "Cover facts after writes"
AT_SCAN_CHOICES: Final = (
    ("Record during scans · Recommended", "record"),
    ("Leave for the Read cover facts job", "off"),
)
AT_WRITE_CHOICES: Final = (
    ("Read again after each write · Recommended", "record"),
    ("Leave for the Read cover facts job", "skip"),
)
ROW_LABELS: Final[dict[str, str]] = {
    "cover_facts_at_scan": AT_SCAN_ROW,
    "cover_facts_read_workers": WORKERS_ROW,
    "cover_facts_at_write": AT_WRITE_ROW,
}


class CoverFactsSettingsGroup(ScalarSettingsEditors):
    """Preferences for capturing embedded cover details at scan time and after writes."""

    search_prefix = ("cover facts", "albums")
    rows = (
        ScalarSettingRow(
            "cover_facts_at_scan",
            AT_SCAN_ROW,
            "coverFactsAtScanComboBox",
            "Whether a scan records the cover facts of the files it reads",
            "choice",
            AT_SCAN_CHOICES,
            terms=("small cover", "mixed covers", "scan"),
        ),
        ScalarSettingRow(
            "cover_facts_read_workers",
            WORKERS_ROW,
            "coverFactsReadWorkersSpinBox",
            "How many files the Read cover facts job reads at once",
            "number",
            minimum=1,
            maximum=4,
            suffix=" files",
            terms=("parallel", "network share"),
        ),
        ScalarSettingRow(
            "cover_facts_at_write",
            AT_WRITE_ROW,
            "coverFactsAtWriteComboBox",
            "Whether the cover facts a write left stale are read again after it",
            "choice",
            AT_WRITE_CHOICES,
            terms=("small cover", "mixed covers", "write", "stale"),
        ),
    )


__all__ = ["AT_SCAN_CHOICES", "AT_WRITE_CHOICES", "ROW_LABELS", "CoverFactsSettingsGroup"]
