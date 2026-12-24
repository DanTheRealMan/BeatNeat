"""Settings > Naming: the accuracy evidence, below the release-rule rows.

Discogs release data as proof of a pre-1965 single, LP or 78 MusicBrainz lacks
(``application/discogs_proof.py``) and the performer/composer credit model
(``application/credit_model.py``), each choice a setting (docs/album-choice-rules.md). Each row's
tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_info.py``, ``ui/setting_details/accuracy_evidence.py``).
"""

from __future__ import annotations

from typing import Final

from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors

ROWS: Final[tuple[ScalarSettingRow, ...]] = (
    ScalarSettingRow(
        "discogs_release_proof",
        "Discogs release proof",
        "discogsReleaseProofComboBox",
        "Whether Discogs release data propose a pre-1965 single, LP or 78 MusicBrainz lacks",
        "choice",
        (
            ("Propose the release for Review · Recommended", "propose"),
            ("Only add Discogs evidence", "corroborate_only"),
            ("Off", "off"),
        ),
        terms=("Discogs", "78", "single", "original release"),
    ),
    ScalarSettingRow(
        "discogs_release_proof_last_year",
        "Discogs proof until",
        "discogsReleaseProofLastYearSpinBox",
        "The latest year a Discogs single or LP counts as proof",
        "number",
        minimum=1900,
        maximum=2100,
        terms=("Discogs", "pre-1965", "year"),
    ),
    ScalarSettingRow(
        "discogs_release_proof_78s_any_year",
        "Discogs 78s",
        "discogsReleaseProof78sCheckBox",
        "Whether a 78 counts as Discogs proof whatever its year",
        "switch",
        text="A 78 (Shellac) counts whatever its year",
        terms=("Discogs", "78", "shellac"),
    ),
    ScalarSettingRow(
        "discogs_release_proof_full_auto",
        "Discogs-only proposals",
        "discogsReleaseProofFullAutoComboBox",
        "What Full Auto does with a release Discogs alone proves",
        "choice",
        (
            ("Leave them for Review · Recommended", "review_only"),
            ("Write a single whose proof is complete", "automatic"),
        ),
        terms=("Discogs", "Full Auto", "Review"),
    ),
    ScalarSettingRow(
        "discogs_release_proof_requests",
        "Discogs lookups per track",
        "discogsReleaseProofRequestsSpinBox",
        "Discogs master and release lookups one track may cost",
        "number",
        minimum=0,
        maximum=6,
        terms=("Discogs", "requests", "rate"),
    ),
    ScalarSettingRow(
        "discogs_release_proof_length_tolerance_seconds",
        "Discogs length tolerance",
        "discogsReleaseProofLengthToleranceSpinBox",
        "How far the song's Discogs length may be from the file's",
        "number",
        minimum=1,
        maximum=15,
        suffix=" s",
        terms=("Discogs", "length", "duration"),
    ),
    ScalarSettingRow(
        "discogs_release_proof_albums",
        "Discogs LPs",
        "discogsReleaseProofAlbumsComboBox",
        "When an LP Discogs lists the song on counts as the song's album",
        "choice",
        (
            ("After the act's proven single · Recommended", "after_single"),
            ("Any LP whose tracklist lists the song", "any_tracklist"),
            ("Singles only", "singles_only"),
        ),
        terms=("Discogs", "LP", "tracklist"),
    ),
    ScalarSettingRow(
        "discogs_release_proof_alternatives",
        "Discogs alternatives",
        "discogsReleaseProofAlternativesSpinBox",
        "The most Discogs proposals offered together",
        "number",
        minimum=1,
        maximum=5,
        terms=("Discogs", "alternatives", "B-side"),
    ),
    ScalarSettingRow(
        "discogs_release_proof_cover",
        "Discogs proposal cover",
        "discogsReleaseProofCoverComboBox",
        "Where the cover of a Discogs proposal comes from",
        "choice",
        (
            ("Its Discogs release's images · Recommended", "discogs_images"),
            ("The usual discovery only", "off"),
        ),
        terms=("Discogs", "cover", "label scan"),
    ),
    ScalarSettingRow(
        "credit_model_composer_artist",
        "Composer as the artist",
        "creditModelComposerArtistComboBox",
        "What research does when the artist tag names the song's composer",
        "choice",
        (
            ("Propose the performer the fingerprint names · Recommended", "propose_performer"),
            ("Hold proposals crediting the composer", "report_only"),
            ("Off", "off"),
        ),
        terms=("composer", "performer", "songwriter"),
    ),
    ScalarSettingRow(
        "credit_model_classical_artist",
        "Classical artist",
        "creditModelClassicalArtistComboBox",
        "The artist written for a classical recording",
        "choice",
        (
            ("The performer · Recommended", "performer"),
            ("The composer", "composer"),
            ('"Composer; performer"', "composer_performer"),
        ),
        terms=("classical", "composer", "orchestra", "conductor"),
    ),
    ScalarSettingRow(
        "credit_model_composer_field",
        "Composer field",
        "creditModelComposerFieldComboBox",
        "The composer field a credit-model proposal writes",
        "choice",
        (
            ("The tagged composer joins it · Recommended", "move_artist"),
            ("Keep the file's composer field", "keep_current"),
        ),
        terms=("composer", "TCOM", "songwriter"),
    ),
    ScalarSettingRow(
        "credit_model_full_auto",
        "Performer proposals",
        "creditModelFullAutoComboBox",
        "What Full Auto does with a credit-model proposal",
        "choice",
        (
            ("Leave them for Review · Recommended", "review_only"),
            ("Write the performer and composer", "automatic"),
        ),
        terms=("composer", "performer", "Full Auto"),
    ),
    ScalarSettingRow(
        "credit_model_work_lookups",
        "Work relationships",
        "creditModelWorkLookupsComboBox",
        "Whether MusicBrainz work relationships name a song's composer",
        "choice",
        (
            ("When cached · Recommended", "cached_only"),
            ("Also request them", "fetch"),
            ("Never", "off"),
        ),
        terms=("MusicBrainz", "work", "composer", "lyricist"),
    ),
    ScalarSettingRow(
        "fill_missing_disc_titles",
        "Disc titles",
        "fillMissingDiscTitlesCheckBox",
        "Fill an empty disc title from the approved release in Apply and Full Auto",
        "switch",
        text="Fill missing disc titles",
        terms=("Fill missing disc titles", "disc subtitle", "box set", "MusicBrainz", "Full Auto"),
    ),
    ScalarSettingRow(
        "classical_work_tags",
        "Classical work tags",
        "classicalWorkTagsCheckBox",
        "Write work and movement from cached MusicBrainz evidence in a confirmed Apply",
        "switch",
        text="Include work and movement in manual Apply",
        terms=("classical", "work", "movement", "MusicBrainz"),
    ),
    ScalarSettingRow(
        "fill_missing_conductor",
        "Fill missing conductor",
        "fillMissingConductorCheckBox",
        "",
        "switch",
        terms=("conductor", "classical", "MusicBrainz", "recording", "TPE3"),
    ),
    ScalarSettingRow(
        "fill_missing_orchestra",
        "Fill missing orchestra",
        "fillMissingOrchestraCheckBox",
        "",
        "switch",
        terms=("orchestra", "ensemble", "classical", "MusicBrainz", "recording"),
    ),
    ScalarSettingRow(
        "fill_missing_soloists",
        "Fill missing soloists",
        "fillMissingSoloistsCheckBox",
        "",
        "switch",
        terms=("soloist", "performer", "instrument", "voice", "classical", "TMCL"),
    ),
    ScalarSettingRow(
        "credit_model_length_tolerance_seconds",
        "Performer length tolerance",
        "creditModelLengthToleranceSpinBox",
        "How far the performer's recording may be from the file's length",
        "number",
        minimum=1,
        maximum=15,
        suffix=" s",
        terms=("performer", "length", "fingerprint"),
    ),
    ScalarSettingRow(
        "credit_model_composer_names",
        "More composers",
        "creditModelComposerNamesEdit",
        "Extra composer names read like the built-in classical composers",
        "text",
        text="Comma-separated names, e.g. Leroy Anderson",
        text_limit=2000,
        terms=("composer", "classical", "names"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


class AccuracyEvidenceSettingsGroup(ScalarSettingsEditors):
    """Settings > Naming: the Discogs release proof and the credit model."""

    rows = ROWS
    search_prefix = ("accuracy evidence",)


__all__ = ["ROWS", "ROW_LABELS", "AccuracyEvidenceSettingsGroup"]
