"""Settings rows for the duplicates audit and batches, removal receipts, credited names in the Plex
check and the same-name split offer.

* Settings > Library, below the user-data restore rows: the duplicates audit's album scope,
  standing refusals checked with every member, transient standing refusals, the removal
  receipts' user-data carry and the stale-report headline.
* Settings > Integrations, below the agent-match and joint-credit rows: one artist's
  credited name in the Plex check, and the same-name split offer.

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/v0800.py``).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QFormLayout

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors

LIBRARY_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "duplicates_audit_album_scope",
        "Duplicates audit: copies on different albums",
        "duplicatesAuditAlbumScopeComboBox",
        "How the duplicates audit reports copies the album scope keeps",
        (
            ("As kept by the album scope · Recommended", "kept_by_album_scope"),
            ("As copies", "copies"),
        ),
        terms=("different_albums", "album scope", "report", "remove_paths", "kept_by_album_scope"),
    ),
    _Row(
        "duplicates_standing_refusal_members",
        "Duplicates batches: standing refusals",
        "duplicatesStandingRefusalMembersComboBox",
        "Whether a remembered group refusal is checked with every member",
        (
            ("Every member · Recommended", "all_members"),
            ("Named members only", "named_only"),
        ),
        terms=("standing refusal", "batches", "refused again", "retry_refused"),
    ),
    _Row(
        "duplicates_transient_refusals",
        "Duplicates batches: outage refusals",
        "duplicatesTransientRefusalsComboBox",
        "What a batches preview does with a remembered refusal Plex's outage caused",
        (
            ("Expire them when read · Recommended", "expire_on_read"),
            ("Keep them", "keep"),
        ),
        terms=("playlists_unreadable", "user_data_unreadable", "transient", "outage", "Plex 503"),
    ),
    _Row(
        "duplicates_receipt_user_data",
        "Duplicates removal: receipts",
        "duplicatesReceiptUserDataComboBox",
        "What a removal receipt says about the user data carried to each kept copy",
        (
            ("Per group · Recommended", "per_group"),
            ("Carry ids only", "ids_only"),
        ),
        terms=("receipt", "carry", "ratings", "plays", "playlists", "journal run id"),
    ),
    _Row(
        "duplicates_report_stale_percent",
        "Duplicates batches: stale report",
        "duplicatesReportStalePercentSpinBox",
        "Share of named paths gone before a batches preview says the report is stale (0: never)",
        minimum=0,
        maximum=100,
        suffix=" %",
        terms=("stale", "report", "not_current_inventory", "audit again"),
    ),
)
PLEX_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "plex_check_credited_names",
        "Plex check: credited names",
        "plexCheckCreditedNamesComboBox",
        "What the Plex check does with one artist credited under a joint-looking name",
        (
            ("Accept the credited name · Recommended", "accept"),
            ("Report it as a difference", "report"),
        ),
        terms=("credited name", "Eric Burdon & War", "artist credit", "accepted difference"),
    ),
    _Row(
        "plex_agent_match_split_offer",
        "Plex agent match: same-name split",
        "plexAgentMatchSplitOfferComboBox",
        "Whether a reviewer is offered the majority act's id for its files without one",
        (("Offer the split · Recommended", "offer"), ("Off", "off")),
        terms=("same name", "The Other Ones", "split", "fill_missing_ids", "minority"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in (*LIBRARY_ROWS, *PLEX_ROWS)}


class V0800SettingsGroup(ScalarSettingsEditors):
    """Build, load and read the duplicates-batch and Plex credited-name rows of two Settings
    forms."""

    rows = tuple(ScalarSettingRow.from_choice_or_number(row) for row in (*LIBRARY_ROWS, *PLEX_ROWS))

    def add_library_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, LIBRARY_ROWS)

    def add_plex_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, PLEX_ROWS)


__all__ = ["LIBRARY_ROWS", "PLEX_ROWS", "ROW_LABELS", "V0800SettingsGroup"]
