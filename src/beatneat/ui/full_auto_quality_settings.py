"""Settings rows for Full Auto's reviewed covers and album proofs, and the cover ranking.

Settings > Library (Full Auto):

* Reviewed covers: keep the reviewed bytes (``full_auto_reviewed_cover_store``): Full Auto's
  preview fetches and checks each reviewed cover and keeps the accepted bytes, so a later fetch
  failure or byte variant uses them;
* Reviewed covers: retry the cover alone (``full_auto_reviewed_cover_retry``): an album change
  whose reviewed cover cannot be obtained is written and the cover left for a cover-only retry;
* Various Artists originals (``full_auto_verify_va_originals``): settled as "Verified correct
  as is" when their tags already name the candidate's release;
* Compilation albums (``full_auto_hold_compilation_albums``): no automatic write keeps or
  writes a chart/DJ/promo compilation album or its generic sleeve;
* Singles as albums (``full_auto_single_album_proof``): an automatic single-as-album write needs
  research's proof that no album carries the song.

Settings > Artwork: edition-aware ranking (``artwork_edition_ranking``), the cover country
(``artwork_original_country_front``) and when a reviewed cover replaces a kept row's cover
(``reviewed_cover_replace_on``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout

from beatneat.config import UserSettings
from beatneat.ui import messages_full_auto as auto
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

_FULL_AUTO = "full_auto_processing_enabled"
_CONFIRM = "confirm_full_auto_processing"
_MODERATE_EVIDENCE = "full_auto_moderate_evidence"
_REVIEWED = "full_auto_reviewed_metadata"
_HELD_COVER = "full_auto_reviewed_cover_on_held_tracks"


class FullAutoExecutionSettingsGroup(ScalarSettingsEditors):
    rows = (
        ScalarSettingRow(
            _FULL_AUTO,
            "Full Auto Process",
            "fullAutoProcessingCheckBox",
            "",
            "switch",
            text="Allow automatic approval, artwork embedding, and file changes",
            tooltip=(
                "Off by default. When enabled, the orange Full Auto Process command can change "
                "selected MP3 files after exact safety previews and verified backups."
            ),
        ),
        ScalarSettingRow(
            _CONFIRM,
            "Full Auto confirmation",
            "confirmFullAutoProcessingCheckBox",
            "",
            "switch",
            text=auto.CONTINUE_ASK(),
            tooltip=auto.CONTINUE_HELP(),
        ),
        ScalarSettingRow(
            "full_auto_media_server_history",
            "When a change would lose history in Jellyfin or Emby",
            "fullAutoMediaServerHistoryComboBox",
            "When a change would lose history in Jellyfin or Emby",
            "choice",
            (("Ask me in Review", "review"), ("Change anyway", "change_anyway")),
            tooltip="Keep affected songs in Review unless you accept the risk to server history.",
        ),
        ScalarSettingRow(
            "full_auto_cue_sheets",
            "When moving a song could break a cue sheet",
            "fullAutoCueSheetsComboBox",
            "When moving a song could break a cue sheet",
            "choice",
            (("Hold for Review", "review"), ("Move anyway", "change_anyway")),
            terms=(".cue", "cue sheet", "FILE", "rename", "move", "companion"),
            tooltip="Keep the current path if a cue sheet names this song or cannot be checked.",
        ),
        ScalarSettingRow(
            "full_auto_album_move_undo",
            "Full Auto album move Undo",
            "fullAutoAlbumMoveUndoCheckBox",
            "",
            "switch",
            text="Offer one Undo for a confirmed whole-album move",
        ),
        ScalarSettingRow(
            _REVIEWED,
            auto.REVIEWED_METADATA.text,
            "fullAutoReviewedMetadataComboBox",
            auto.REVIEWED_METADATA.text,
            "choice",
            (
                (auto.REVIEW_PROTECT.text, "protect"),
                (auto.REVIEW_SUGGEST.text, "suggest"),
                (auto.REVIEW_AUTOMATIC.text, "automatic"),
            ),
            terms=("reviewer decisions", "reviewed metadata", "reviewed tags", "keep current"),
            tooltip=auto.REVIEW_SUMMARY(),
        ),
        ScalarSettingRow(
            _MODERATE_EVIDENCE,
            "Moderate evidence",
            "fullAutoModerateEvidenceComboBox",
            "",
            "choice",
            (
                (
                    "Write confident fields; keep uncertain ones · Recommended",
                    "apply_confident_fields",
                ),
                ("Hold the whole track for Review", "hold_track"),
                (auto.SKIP_SONG.text, "skip"),
            ),
            tooltip=auto.MODERATE_OPTIONS(),
            terms=("low confidence", "skip", "moderate evidence"),
        ),
    )

    def __init__(self, settings: UserSettings, change_held_cover: Callable[[bool], None]) -> None:
        super().__init__(settings)
        processing = cast(QCheckBox, self.controls[_FULL_AUTO])
        for field in (_CONFIRM, _MODERATE_EVIDENCE, _REVIEWED):
            dependent = self.controls[field]
            dependent.setEnabled(processing.isChecked())
            processing.toggled.connect(dependent.setEnabled)
        processing.toggled.connect(change_held_cover)


class HeldCoverSettingsGroup(ScalarSettingsEditors):
    rows = (
        ScalarSettingRow(
            _HELD_COVER,
            "Held tracks' covers",
            "fullAutoReviewedCoverOnHoldCheckBox",
            "Full Auto embeds the reviewed cover of a held track without changing its tags",
            "switch",
            text="Embed a held track's reviewed cover (cover only)",
            tooltip=(
                "When Full Auto holds a track (your decision stands, Verified correct as is, a "
                "kept source version, a provider retry) and a cover was chosen for it in "
                "artwork_choices, that cover is embedded on its own, exactly like Embed with "
                "scope exact: the tags, name and album stay, and the track stays held. Never "
                "for a damaged or changed file, a write the writer would refuse, a full recovery "
                "location or a release kept whole. Off: the chosen cover is reported and not "
                "embedded. Default on."
            ),
        ),
    )

    def set_full_auto_enabled(self, enabled: bool) -> None:
        self.controls[_HELD_COVER].setEnabled(enabled)


class FullAutoQualitySettingsGroup(ScalarSettingsEditors):
    """Reviewed cover and automatic album-proof preferences."""

    rows = (
        ScalarSettingRow(
            "full_auto_reviewed_cover_store",
            "Reviewed covers: keep the bytes",
            "fullAutoReviewedCoverStoreCheckBox",
            "Full Auto keeps the bytes of each reviewed cover it fetched and checked",
            "switch",
            text="Keep the reviewed covers' bytes",
            terms=("reviewed cover store", "keep reviewed cover", "cover bytes"),
            tooltip=(
                "On by default. When Full Auto previews a batch, each reviewed cover chosen by "
                "its URL and SHA-256 is fetched and checked now, and the accepted bytes are kept "
                "in the reviewed-cover store (in the application's data folder, by SHA-256). A "
                "write whose download then fails, or serves other bytes than the reviewed ones, "
                "uses the kept bytes. Covers checked by a write or an Embed preview are kept "
                "too. Off: nothing is fetched before the write and nothing is kept."
            ),
        ),
        ScalarSettingRow(
            "full_auto_reviewed_cover_retry",
            "Reviewed covers: retry alone",
            "fullAutoReviewedCoverRetryCheckBox",
            (
                "Write the approved album when its reviewed cover cannot be obtained, and retry "
                "the cover alone later"
            ),
            "switch",
            text="Write the album, retry the reviewed cover alone",
            terms=("cover retry", "retry cover", "deferred album"),
            tooltip=(
                "On by default. If the reviewed cover cannot be fetched or matched at the "
                "write, the approved album and tags are written and the cover waits for a "
                "retry. Preview and confirm the cover retry when the image is available. "
                "Turn this off to hold the album change when its reviewed cover is "
                "missing."
            ),
        ),
        ScalarSettingRow(
            "full_auto_verify_va_originals",
            "Various Artists originals",
            "fullAutoVerifyVaOriginalsCheckBox",
            "Settle a Various Artists original whose tags already name its candidate's release",
            "switch",
            text="Verify Various Artists originals as they are",
            terms=("various artists original", "verified correct as is", "va original"),
            tooltip=(
                "On by default. A soundtrack or compilation that was the song's first release is "
                "settled as 'Verified correct as is' when its tags already name the release of "
                "its Review (or rank-1) candidate: look-alike punctuation (U+2236 for ':'), "
                "quotes, case and 'Vol.'/'Volume' do not count, and the date may be one day from "
                "the candidate's original date (or the same year when either has only a year). "
                "Nothing is written. Off: only exact agreement settles a track."
            ),
        ),
        ScalarSettingRow(
            "full_auto_hold_compilation_albums",
            "Compilation albums",
            "fullAutoHoldCompilationAlbumsCheckBox",
            "Full Auto never writes or keeps a chart, promo or DJ compilation album automatically",
            "switch",
            text="Never write a chart or promo compilation album",
            terms=("compilation album", "chart compilation", "billboard", "generic sleeve"),
            tooltip=(
                "On by default. Full Auto's automatic, confident and identity routes never write "
                "or keep a chart, promo or DJ compilation series (Promo Only, Now That's What I "
                "Call..., Billboard, Hits of..., Totally Hits, Kidz Bop, Ministry of Sound, Top "
                "of the Pops, Jukebox Hits, Dance Mix USA, DJ mixes) or a Various Artists "
                "compilation research did not prove the song's original as the track's album, "
                "nor change the album while the series' generic sleeve stays embedded: such "
                "tracks are held for Review. Your own approvals are written as they stand. Off: "
                "an automatic route may write or keep a compilation album when the evidence "
                "otherwise allows it."
            ),
        ),
        ScalarSettingRow(
            "full_auto_single_album_proof",
            "Singles as albums",
            "fullAutoSingleAlbumProofCheckBox",
            (
                "Full Auto writes a single as the album only when research proved no album "
                "carries the song"
            ),
            "switch",
            text="A single as the album needs proof that no album has it",
            terms=("single as album", "single only"),
            tooltip=(
                "On by default. Full Auto writes a single as a track's album automatically only "
                "when research proved that no album carries the song (the single-only rule); "
                "otherwise the track is held for Review. Off: a single may be written as the "
                "album whenever the automatic evidence otherwise allows it."
            ),
        ),
    )

    @property
    def cover_store(self) -> WrappingCheckBox:
        return cast(WrappingCheckBox, self.controls["full_auto_reviewed_cover_store"])

    @property
    def cover_retry(self) -> WrappingCheckBox:
        return cast(WrappingCheckBox, self.controls["full_auto_reviewed_cover_retry"])

    @property
    def va_originals(self) -> WrappingCheckBox:
        return cast(WrappingCheckBox, self.controls["full_auto_verify_va_originals"])

    @property
    def compilation_albums(self) -> WrappingCheckBox:
        return cast(WrappingCheckBox, self.controls["full_auto_hold_compilation_albums"])

    @property
    def single_proof(self) -> WrappingCheckBox:
        return cast(WrappingCheckBox, self.controls["full_auto_single_album_proof"])


# 0.7.90: artwork_original_country_front; reviewed_cover_replace_on.
COVER_COUNTRY_ROW = "Cover country"
KEPT_ROW_COVER_ROW = "Replace a kept row's cover"


class ArtworkEditionSettingsGroup:
    """Settings > Artwork: the edition-aware cover ranking (on by default), the cover country
    and a kept row's cover."""

    def __init__(self, settings: UserSettings) -> None:
        self.edition_ranking = WrappingCheckBox("Rank covers by edition")
        self.edition_ranking.setObjectName("artworkEditionRankingCheckBox")
        self.edition_ranking.setAccessibleName(
            "Rank the album's own edition first: explicit or clean, edition titles, stickers"
        )
        self.edition_ranking.setToolTip(
            "On by default. A store's explicit or clean edition that is not the one the "
            "candidate (or its release's own scan) shows ranks below the one that is; within "
            "one design an entry titled Remastered, Expanded, Deluxe, Bonus Track Version or "
            "Anniversary ranks below the original edition's copy; an archive scan whose comment "
            "names a sticker, obi or hype sticker ranks down; and a pre-1970 single's store "
            "graphic ranks below the release's own archive or Discogs image. Off: editions, "
            "edition titles and sticker comments do not move a cover."
        )
        set_search_terms(
            self.edition_ranking,
            "edition ranking",
            "explicit clean",
            "remastered cover",
            "hype sticker",
        )
        # 0.7.90: the original country's front first.
        self.country = QComboBox()
        self.country.setObjectName("artworkOriginalCountryFrontComboBox")
        self.country.setAccessibleName("Which country's edition an album's front comes from")
        self.country.addItem("The original country's front · Recommended", "original_country")
        self.country.addItem("Any country", "any_country")
        self.country.setToolTip(
            "Recommended: a front of an edition issued in another country than the album's "
            "original one (its earliest edition's) ranks below every original-country front and "
            "is offered only when nothing else is usable. Any country: the country does not "
            "matter."
        )
        set_search_terms(self.country, "cover country", "original country", "regional cover")
        # 0.7.90: a kept row's cover is replaced only when it is wrong or missing.
        self.replace_on = QComboBox()
        self.replace_on.setObjectName("reviewedCoverReplaceOnComboBox")
        self.replace_on.setAccessibleName(
            "When a reviewed cover replaces the current cover of a kept row"
        )
        self.replace_on.addItem("Only when wrong or missing · Recommended", "wrong_or_missing")
        self.replace_on.addItem("Also when small or another edition's", "also_small_or_foreign")
        self.replace_on.setToolTip(
            "Recommended: on a row whose tags are kept, a reviewed cover replaces the file's "
            "current cover only when that cover is wrong or missing, not when the reviewed one is "
            "just a larger copy of the same picture or the pin says it replaces a small or "
            "another edition's cover. The other choice writes it in every case."
        )
        set_search_terms(self.replace_on, "kept row", "replace cover", "small cover")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Cover editions", self.edition_ranking)
        form.addRow(COVER_COUNTRY_ROW, self.country)
        form.addRow(KEPT_ROW_COVER_ROW, self.replace_on)

    def set_values(self, settings: UserSettings) -> None:
        self.edition_ranking.setChecked(settings.artwork_edition_ranking)
        self.country.setCurrentIndex(
            max(self.country.findData(settings.artwork_original_country_front), 0)
        )
        self.replace_on.setCurrentIndex(
            max(self.replace_on.findData(settings.reviewed_cover_replace_on), 0)
        )

    def values(self) -> dict[str, Any]:
        return {
            "artwork_edition_ranking": self.edition_ranking.isChecked(),
            "artwork_original_country_front": str(self.country.currentData()),
            "reviewed_cover_replace_on": str(self.replace_on.currentData()),
        }


__all__ = [
    "COVER_COUNTRY_ROW",
    "KEPT_ROW_COVER_ROW",
    "ArtworkEditionSettingsGroup",
    "FullAutoQualitySettingsGroup",
]
