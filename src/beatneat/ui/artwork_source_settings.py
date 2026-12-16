"""Settings > Covers: the basic cover source preferences."""

from __future__ import annotations

from typing import Any

from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors


class ArtworkSourceSettingsGroup(ScalarSettingsEditors):
    rows = (
        ScalarSettingRow(
            "artwork_allow_artist_images_without_licence",
            "Allow artist images without a stated licence",
            "artworkAllowUnstatedArtistImageLicenceCheckBox",
            "Allow artist images without a stated licence",
            "switch",
            tooltip=(
                "Still requires a separate confirmation for each source and image. "
                "Use only for your own library when you have permission."
            ),
        ),
        ScalarSettingRow(
            "artwork_release_group_enabled",
            "Exact album source",
            "artworkReleaseGroupCheckBox",
            "",
            "switch",
            text="Cover Art Archive album-group lookup",
            tooltip=(
                "Checks the representative cover for the exact MusicBrainz album group in the "
                "first parallel search wave. No credential is required."
            ),
        ),
        ScalarSettingRow(
            "artwork_local_sources_enabled",
            "Local source",
            "artworkLocalSourcesCheckBox",
            "",
            "switch",
            text="Folder images and exact-album sibling tracks",
            tooltip=(
                "Reuses cover.jpg, folder.jpg, front.jpg, or embedded artwork from a same-folder "
                "track whose artist and album tags match exactly."
            ),
        ),
        ScalarSettingRow(
            "artwork_storefront_country",
            "Apple cover storefront",
            "artworkStorefrontCountryEdit",
            "Apple cover storefront",
            "text",
            text="Automatic",
            text_limit=2,
            tooltip="Enter a two-letter country for Apple cover searches, such as JP.",
        ),
        ScalarSettingRow(
            "artwork_plex_source_enabled",
            "Plex source",
            "artworkPlexSourceCheckBox",
            "",
            "switch",
            text="Current path-matched Plex artwork",
            tooltip="When Plex is fully configured, checks artwork on the exact mapped Plex track.",
        ),
        ScalarSettingRow(
            "artwork_include_linked_discogs",
            "Linked Discogs releases",
            "artworkLinkedDiscogsCheckBox",
            "Artwork discovery always checks the Discogs releases MusicBrainz links",
            "switch",
            text="Always check the Discogs releases MusicBrainz links",
            tooltip=(
                "Every artwork search also asks the Discogs releases the exact "
                "MusicBrainz releases link for their images (at most three), not only "
                "when fewer than three covers were found. A pre-LP single without a "
                "picture sleeve often has only a label scan, on Discogs. Each search then "
                "makes up to three more rate-limited MusicBrainz and Discogs requests "
                "(the stored Discogs token raises the limit). Off by default. An "
                "individual search can also ask the linked releases."
            ),
        ),
        ScalarSettingRow(
            "artwork_max_parallel_sources",
            "Parallel source limit",
            "artworkParallelSourcesSpinBox",
            "",
            "number",
            minimum=1,
            maximum=8,
            tooltip=(
                "Maximum independent artwork sources searched at once. Provider rate limits, the "
                "overall time budget, image byte limits, and deterministic ranking still apply."
            ),
        ),
    )

    def values(self) -> dict[str, Any]:
        values = super().values()
        values["artwork_storefront_country"] = values["artwork_storefront_country"].upper()
        return values
