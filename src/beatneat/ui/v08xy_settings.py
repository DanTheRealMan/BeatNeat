"""Settings rows for personal words in names and older fingerprint failures (0.8.x, part Y).

* Settings > Identification and research > Non-music content, below Personal recordings: when a
  name's personal words mark a file as a personal recording (``content_personal_name_words``).
* Settings > Identification and research > Fingerprints, below the decode fallback: whether a
  failure an older fingerprint engine made is retried (``fingerprint_retry_outdated_failures``).
* Settings > Plex and media servers > Regroup and merge, below Duplicate albums across folders:
whether an album
  Plex split after a batched write is merged (``plex_merge_split_albums_after_writes``).

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/fingerprint_failures.py``).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QFormLayout

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.v0795_settings import _ComboRows

CONTENT_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "content_personal_name_words",
        "Personal words in names",
        "contentPersonalNameWordsComboBox",
        "When words such as family or my son in a name mark a file as a personal recording",
        (
            ("Only for files without tags · Recommended", "untagged_only"),
            ("Wherever they appear", "always"),
            ("Never", "off"),
        ),
        terms=("family", "my son", "my daughter", "home recordings", "personal", "voicemail"),
    ),
)
FINGERPRINT_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "fingerprint_retry_outdated_failures",
        "Fingerprint failures from an older version",
        "fingerprintRetryOutdatedComboBox",
        "Whether a file whose fingerprint failed under an older version is fingerprinted again",
        (
            ("Retry automatically · Recommended", "automatic"),
            ("Only when asked", "ask"),
            ("Never", "off"),
        ),
        terms=("retry", "failed fingerprint", "older version", "unreadable", "fpcalc"),
    ),
)
PLEX_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "plex_merge_split_albums_after_writes",
        "Albums Plex split after writes",
        "plexMergeSplitAlbumsComboBox",
        "Whether a folder's album that Plex split into several albums after a write is merged",
        (
            ("Merge them automatically · Recommended", "automatic"),
            ("List them for me to merge", "ask"),
            ("Leave them", "off"),
        ),
        terms=("split album", "duplicate album", "merge", "Plex", "same folder"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {
    row.field: row.label for row in (*CONTENT_ROWS, *FINGERPRINT_ROWS, *PLEX_ROWS)
}


class V08XYSettingsGroup(_ComboRows):
    """Build, load and read the Non-music content and Fingerprints rows."""

    rows = (*CONTENT_ROWS, *FINGERPRINT_ROWS, *PLEX_ROWS)

    def add_content_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, CONTENT_ROWS)

    def add_fingerprint_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, FINGERPRINT_ROWS)

    def add_plex_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, PLEX_ROWS)


__all__ = ["CONTENT_ROWS", "FINGERPRINT_ROWS", "PLEX_ROWS", "ROW_LABELS", "V08XYSettingsGroup"]
