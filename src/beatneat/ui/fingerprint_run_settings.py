"""Settings > Fingerprinting: the library's missing fingerprints as one run.

``library.fingerprint.missing`` (``automation/fingerprint_runs.py``) fingerprints every Library
file never fingerprinted, in chunks admitted one at a time to the research lane. The rows:

* Skip folders (``fingerprint_skip_folders``): folder names ("Audio Books", anywhere in a path)
  or folder paths, one per line, whose files the run leaves out;
* Files per chunk (``fingerprint_run_chunk_size``);
* fpcalc processes at once (``fingerprint_run_workers``).

Each row's info button and search text come from its settings-reference row and its informational
(``ui/setting_details/providers.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QFormLayout, QPlainTextEdit, QSpinBox

from beatneat.config import UserSettings
from beatneat.ui.exact_values import entered_lines, show_lines
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors
from beatneat.ui.settings_workspace import set_search_terms

SKIP_ROW: Final = "Missing fingerprints: skip folders"
CHUNK_ROW: Final = "Missing fingerprints: files per chunk"
WORKERS_ROW: Final = "Missing fingerprints: fpcalc processes"
SKIP_FOLDERS_EXAMPLE: Final = "Audio Books\nPodcasts"


def unique_folders(entries: list[str]) -> list[str]:
    """The folders in the order given, each once (case ignored)."""

    found: dict[str, str] = {}
    for entry in entries:
        found.setdefault(entry.casefold(), entry)
    return list(found.values())


class FingerprintRunSettingsGroup:
    """Build, load and read the missing-fingerprints rows of the Fingerprinting settings form."""

    def __init__(self, settings: UserSettings) -> None:
        self.skip = QPlainTextEdit()
        self.skip.setMaximumHeight(96)
        self.skip.setObjectName("fingerprintSkipFoldersEdit")
        self.skip.setAccessibleName(
            "Folders that Fingerprint missing files leaves out, one per line"
        )
        self.skip.setPlaceholderText(SKIP_FOLDERS_EXAMPLE)
        self.skip.setToolTip(
            "Fingerprint missing files leaves out the files below these folders. Enter "
            "folder names or paths, one per line. Folder names match at any "
            "level and ignore case. An explicit selection of folders to skip overrides "
            "this list."
        )
        set_search_terms(self.skip, "audio books", "fingerprint missing", "skip folders")
        self.chunk = QSpinBox()
        self.chunk.setObjectName("fingerprintRunChunkSizeSpinBox")
        self.chunk.setAccessibleName("Files per chunk of the missing fingerprints run")
        self.chunk.setRange(16, 1_000)
        self.chunk.setSuffix(" files")
        self.chunk.setToolTip(
            "Each chunk fingerprints just its own files. Writes to other files can run "
            "beside it. A write to a file in the chunk waits for that chunk. Default 256."
        )
        set_search_terms(self.chunk, "fingerprint missing", "chunk")
        self.workers = QSpinBox()
        self.workers.setObjectName("fingerprintRunWorkersSpinBox")
        self.workers.setAccessibleName(
            "fpcalc processes the missing fingerprints run starts at once"
        )
        self.workers.setRange(1, 8)
        self.workers.setToolTip(
            "How many files are fingerprinted at once (one fpcalc process each). Default 8: "
            "the most a gigabit network share serves faster."
        )
        set_search_terms(self.workers, "fingerprint missing", "fpcalc", "parallel")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(SKIP_ROW, self.skip)
        form.addRow(CHUNK_ROW, self.chunk)
        form.addRow(WORKERS_ROW, self.workers)

    def set_values(self, settings: UserSettings) -> None:
        show_lines(self.skip, settings.fingerprint_skip_folders)
        self.chunk.setValue(settings.fingerprint_run_chunk_size)
        self.workers.setValue(settings.fingerprint_run_workers)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "fingerprint_skip_folders": unique_folders(entered_lines(self.skip)),
            "fingerprint_run_chunk_size": self.chunk.value(),
            "fingerprint_run_workers": self.workers.value(),
        }


class FingerprintPreferencesSettingsGroup(ScalarSettingsEditors):
    """The preferences for new fingerprint work and confirmed AcoustID contributions."""

    rows = (
        ScalarSettingRow(
            "automatic_fingerprinting",
            "Automatic fingerprinting",
            "automaticFingerprintingCheckBox",
            "",
            "switch",
            text="Queue after metadata inspection",
            tooltip=(
                "After each scan, fingerprint newly inspected files in cancellable "
                "500-file batches."
            ),
        ),
        ScalarSettingRow(
            "acoustid_contributions_enabled",
            "AcoustID contributions",
            "acoustidContributionsEnabledCheckBox",
            "",
            "switch",
            text="Allow confirmed AcoustID contributions",
        ),
    )
