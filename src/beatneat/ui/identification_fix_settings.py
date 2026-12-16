"""Settings rows of the identification fixes (0.8.x unreleased, part F).

* Settings > Albums and releases > Singles, edits and versions, below Edit's album: a
  fingerprint-confirmed edit's parent album (``album_choice_fingerprint_edit``).
* Settings > Identification and research > MusicBrainz mirror, below the mirror's fallback and
health:
  how often a busy mirror answer is asked again (``musicbrainz_mirror_busy_retries``) and the
  longest one MusicBrainz browse may take (``musicbrainz_browse_time_limit_seconds``).

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/album_choice.py``, ``ui/setting_details/providers.py``).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QFormLayout

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors

ALBUM_CHOICE_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "album_choice_fingerprint_edit",
        "Fingerprint-confirmed edit",
        "albumChoiceFingerprintEditComboBox",
        "Album of an edit whose fingerprint and two catalogs agree on the song's album",
        (
            ("Accept it on the parent album · Recommended", "parent_album"),
            ("Hold it for Review", "review"),
        ),
        terms=("video edit", "music video", "AcoustID", "parent album", "intro", "outro"),
    ),
)
PROVIDER_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "musicbrainz_mirror_busy_retries",
        "MusicBrainz mirror: busy retries",
        "musicbrainzMirrorBusyRetriesSpinBox",
        "How often a busy answer (HTTP 503 or 504) is asked the mirror again before the cooldown",
        minimum=0,
        maximum=8,
        terms=("mirror", "Solr", "503", "busy", "cold cache", "retry", "backoff"),
    ),
    _Row(
        "musicbrainz_browse_time_limit_seconds",
        "MusicBrainz browse: time limit",
        "musicbrainzBrowseTimeLimitSecondsSpinBox",
        "The longest one MusicBrainz browse may take, its answer included",
        minimum=10,
        maximum=600,
        suffix=" s",
        terms=("browse", "release group", "editions", "slow", "mirror", "time limit"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {
    row.field: row.label for row in (*ALBUM_CHOICE_ROWS, *PROVIDER_ROWS)
}


class IdentificationFixSettingsGroup(ScalarSettingsEditors):
    """Build, load and read the identification fixes' rows of two Settings groups."""

    rows = tuple(
        ScalarSettingRow.from_choice_or_number(row) for row in (*ALBUM_CHOICE_ROWS, *PROVIDER_ROWS)
    )

    def add_album_choice_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, ALBUM_CHOICE_ROWS)

    def add_provider_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, PROVIDER_ROWS)


__all__ = ["ALBUM_CHOICE_ROWS", "PROVIDER_ROWS", "ROW_LABELS", "IdentificationFixSettingsGroup"]
