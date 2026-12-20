"""Settings > Library (Full Auto): reviewed covers and Full Auto's holds for doubtful proposals,
below the Full Auto rules.

A reviewer can pin a Discogs 150-pixel ``uri150`` thumbnail as an album cover, and Full Auto can
propose values that contradict the album-choice rules. Each choice is a setting:

* Reviewed covers: preferred minimum size (``reviewed_cover_min_pixels``), below the preferred
  size (``reviewed_cover_below_minimum``: smaller art rather than none), Discogs full size
  (``reviewed_cover_discogs_full_size``), Discogs reviewer download
  (``reviewed_cover_discogs_same_url``), re-encoded image (``reviewed_cover_reencoded_pin``) and
  Cover Art Archive rendition (``reviewed_cover_caa_rendition_fallback``);
* Catalog album the fingerprint disputes (``full_auto_fingerprint_disagrees_release``);
* Unreliable file header (``full_auto_unreliable_header_duration``);
* Placeholder titles (``full_auto_placeholder_title``);
* Damaged or joined file (``duration_mismatch_hold``).

Each row's info button and search text come from its settings-reference row and its informational
(``ui/setting_details/rereview.py``).
"""

from __future__ import annotations

from typing import Final

from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors

_CHOICES: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "full_auto_fingerprint_disagrees_release": (
        ("Leave the album for Review · Recommended", "review"),
        ("Write the catalog's album", "allow"),
    ),
    "full_auto_unreliable_header_duration": (
        ("Leave the album for Review · Recommended", "review"),
        ("Trust the decoded length", "decoded"),
    ),
    "full_auto_placeholder_title": (
        ("Leave it for Review · Recommended", "review"),
        ("Allow the match", "allow"),
    ),
    # 0.7.92: decoded audio far longer than the file header.
    "duration_mismatch_hold": (
        ("Hold it for a listen · Recommended", "hold_for_listen"),
        ("Compare the decoded length", "decoded_length"),
    ),
    # 0.7.92: a pin its provider re-encoded; a pinned Cover Art Archive
    # rendition that fails.
    "reviewed_cover_reencoded_pin": (
        ("Accept the same picture · Recommended", "perceptual_match"),
        ("Only the reviewed bytes", "exact_bytes"),
    ),
    "reviewed_cover_caa_rendition_fallback": (
        ("Try the image's other renditions · Recommended", "other_renditions"),
        ("Only the pinned address", "pinned_url_only"),
    ),
    # 0.7.86: smaller art rather than none.
    "reviewed_cover_below_minimum": (
        ("Allow it when nothing larger exists · Recommended", "allow_when_no_larger"),
        ("Refuse it", "refuse"),
        ("Always allow it", "always_allow"),
    ),
}
ROW_LABELS: Final[dict[str, str]] = {
    "reviewed_cover_min_pixels": "Reviewed covers: preferred minimum size",
    "reviewed_cover_below_minimum": "Reviewed covers: below the preferred size",
    "reviewed_cover_discogs_full_size": "Reviewed covers: Discogs full size",
    "reviewed_cover_discogs_same_url": "Reviewed covers: Discogs reviewer download",
    "reviewed_cover_reencoded_pin": "Reviewed covers: re-encoded image",
    "reviewed_cover_caa_rendition_fallback": "Reviewed covers: Cover Art Archive rendition",
    "full_auto_fingerprint_disagrees_release": "Catalog album the fingerprint disputes",
    "full_auto_unreliable_header_duration": "Unreliable file header",
    "full_auto_placeholder_title": "Placeholder titles",
    "duration_mismatch_hold": "Damaged or joined file (length mismatch)",
}


class RereviewSettingsGroup(ScalarSettingsEditors):
    """Reviewed cover and doubtful match preferences."""

    rows = (
        ScalarSettingRow(
            "reviewed_cover_min_pixels",
            ROW_LABELS["reviewed_cover_min_pixels"],
            "reviewedCoverMinPixelsSpinBox",
            (
                "Preferred smallest short side, in pixels, of a reviewed cover Full Auto and "
                "cover-only writes embed"
            ),
            "number",
            minimum=0,
            maximum=3000,
            step=50,
            suffix=" px",
            special_value_text="No minimum",
            terms=("reviewed cover", "thumbnail", "cover size", "uri150", "minimum"),
        ),
        ScalarSettingRow(
            "reviewed_cover_below_minimum",
            ROW_LABELS["reviewed_cover_below_minimum"],
            "reviewedCoverBelowMinimumComboBox",
            "What happens to a reviewed cover under the preferred minimum size",
            "choice",
            _CHOICES["reviewed_cover_below_minimum"],
            terms=("held tracks", "reviewed cover", "small cover", "cover size", "minimum"),
        ),
        ScalarSettingRow(
            "reviewed_cover_discogs_full_size",
            ROW_LABELS["reviewed_cover_discogs_full_size"],
            "reviewedCoverDiscogsFullSizeCheckBox",
            "Replace a reviewed Discogs thumbnail by the full image of the same Discogs image",
            "switch",
            text="Use the full image of a Discogs thumbnail",
            terms=("discogs", "thumbnail", "full size", "uri150"),
        ),
        ScalarSettingRow(
            "reviewed_cover_discogs_same_url",
            ROW_LABELS["reviewed_cover_discogs_same_url"],
            "reviewedCoverDiscogsSameUrlCheckBox",
            (
                "Accept a reviewed Discogs pin when the same signed URL serves the reviewed "
                "bytes to a reviewer's request and the tool's download is the same picture"
            ),
            "switch",
            text="Check a Discogs pin as the reviewer downloaded it",
            terms=("discogs", "sha256", "reviewed cover", "perceptual", "webp"),
        ),
        ScalarSettingRow(
            "reviewed_cover_reencoded_pin",
            ROW_LABELS["reviewed_cover_reencoded_pin"],
            "reviewedCoverReencodedPinComboBox",
            (
                "Whether a reviewed cover its provider serves in other bytes is accepted as the "
                "same picture"
            ),
            "choice",
            _CHOICES["reviewed_cover_reencoded_pin"],
            terms=(
                "held tracks",
                "reviewed cover",
                "re-encoded",
                "sha256",
                "perceptual",
                "deezer",
                "cdn",
            ),
        ),
        ScalarSettingRow(
            "reviewed_cover_caa_rendition_fallback",
            ROW_LABELS["reviewed_cover_caa_rendition_fallback"],
            "reviewedCoverCaaRenditionFallbackComboBox",
            (
                "Whether a pinned Cover Art Archive rendition that fails is replaced by another "
                "rendition of the same image"
            ),
            "choice",
            _CHOICES["reviewed_cover_caa_rendition_fallback"],
            terms=(
                "held tracks",
                "reviewed cover",
                "cover art archive",
                "rendition",
                "http 500",
                "thumbnail",
            ),
        ),
        ScalarSettingRow(
            "full_auto_fingerprint_disagrees_release",
            ROW_LABELS["full_auto_fingerprint_disagrees_release"],
            "fullAutoFingerprintDisagreesReleaseComboBox",
            "The catalog route for a proposal the file's fingerprint does not name",
            "choice",
            _CHOICES["full_auto_fingerprint_disagrees_release"],
            terms=("held tracks", "catalog route", "fingerprint", "Full Auto"),
        ),
        ScalarSettingRow(
            "full_auto_unreliable_header_duration",
            ROW_LABELS["full_auto_unreliable_header_duration"],
            "fullAutoUnreliableHeaderDurationComboBox",
            "An album write of a file whose header length disagrees with its audio",
            "choice",
            _CHOICES["full_auto_unreliable_header_duration"],
            terms=("held tracks", "header", "duration", "length", "Full Auto"),
        ),
        ScalarSettingRow(
            "full_auto_placeholder_title",
            ROW_LABELS["full_auto_placeholder_title"],
            "fullAutoPlaceholderTitleComboBox",
            "A proposal matched on a placeholder title such as Track01",
            "choice",
            _CHOICES["full_auto_placeholder_title"],
            terms=("held tracks", "placeholder", "track01", "Full Auto"),
        ),
        ScalarSettingRow(
            "duration_mismatch_hold",
            ROW_LABELS["duration_mismatch_hold"],
            "durationMismatchHoldComboBox",
            "A file whose decoded audio runs much longer than its header's length",
            "choice",
            _CHOICES["duration_mismatch_hold"],
            terms=(
                "held tracks",
                "duration",
                "length",
                "damaged",
                "concatenated",
                "duration_mismatch",
            ),
        ),
    )


__all__ = ["ROW_LABELS", "RereviewSettingsGroup"]
