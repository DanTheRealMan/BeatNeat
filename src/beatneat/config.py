"""Application configuration and platform-specific paths.

Path derivation is intentionally side-effect free. Callers decide when to create directories,
which keeps imports and tests from writing anywhere on the user's machine.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    EnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from beatneat.application.media_server_settings import (
    JRiverConnection,
    KodiConnection,
    MediaServerConnection,
    NavidromeConnection,
    TrustedCertificate,
    validate_kodi_devices,
    validate_trusted_certificates,
)
from beatneat.domain.artist_alphabet import parse_languages, parse_scripts, scripts_text
from beatneat.domain.audio_quality import (
    DEFAULT_CODEC_EQUIVALENCE,
    QUALITY_FACTORS,
    validate_codec_equivalence,
    validate_factors,
)
from beatneat.domain.content_class import keyword_overrides, keyword_overrides_text
from beatneat.domain.curation_rules import (
    DEFAULT_CONVENTION_ALBUMS,
    DEFAULT_DATE_SOURCE_ORDER,
    date_source_order,
    name_list,
    preferred_spellings,
    preferred_spellings_text,
)
from beatneat.domain.duplicate_copies import (
    DEFAULT_LOCATION_PRIORITY,
    validate_location_priority,
)
from beatneat.domain.field_policies import Policy
from beatneat.domain.library import (
    LIBRARY_RECENT_CHANGES_DEFAULT_DAYS,
    LIBRARY_RECENT_CHANGES_MAX_DAYS,
)
from beatneat.domain.name_lists import join_names, split_names
from beatneat.domain.placeholder_tags import DEFAULT_LIBRARY_CONTAINER_FOLDERS
from beatneat.domain.representative_cover import DEFAULT_SEARCHED_KINDS, searched_kinds
from beatneat.domain.review_album_agreement import AlbumAgreement
from beatneat.domain.tag_editor import MAX_CUSTOM_FIELDS, CustomTagName
from beatneat.environment_names import BEATNEAT_PREFIX, LEGACY_PREFIX, check_settings_sources
from beatneat.installer import DEFAULT_DOWNLOAD_RETENTION_DAYS, MAX_DOWNLOAD_RETENTION_DAYS
from beatneat.platform_paths import APP_AUTHOR as APP_AUTHOR
from beatneat.platform_paths import PATH_VERSION as PATH_VERSION
from beatneat.platform_paths import AppPaths as AppPaths
from beatneat.providers.credentials import github_reference_problem

type HomeSection = Literal["figures", "quality", "configuration", "decisions", "jobs", "activity"]

# 0.8.62 (job controls): what closing the window does to a long job that runs on the automation
# server (one this window started or continued there): it keeps running there, or it is paused
# (its progress kept for Continue). A job that runs in the window's own process always pauses on
# close, whatever this says. Provisional default:
# this one constant is the only line to change.
type ServerJobOnWindowClose = Literal["keep_running", "pause"]
DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE: ServerJobOnWindowClose = "keep_running"

# 0.8.59: Home's Waiting for you strip ("queues") is gone; Your
# decisions carries its queues and Running and next its running summary. A saved settings
# document or a settings profile that lists it reads without it.
RETIRED_HOME_SECTIONS = frozenset({"queues"})

HOME_SECTION_LABELS: dict[HomeSection, str] = {
    "figures": "Library figures",
    "quality": "Library quality",
    "configuration": "Configuration and health",
    "decisions": "Your decisions",
    "activity": "Recent activity",
    "jobs": "Running and next",
}

type DocumentationWidth = Literal["automatic", "comfortable", "wide", "full"]

# 0.7.71: a setting a release retired, and what replaced it (UserSettings._retired_settings).
RETIRED_STALE_HOLDS_FIELD = "reviewer_decision_stale_holds"
RETIRED_SETTINGS = {RETIRED_STALE_HOLDS_FIELD: "reviewer_decision_stale_route"}


@dataclass(frozen=True, slots=True)
class RetiredSettingValue:
    """A choice a release no longer offers, the nearest choice it becomes, and why (0.8.59)."""

    field: str
    retired: str
    replacement: str
    reason: str


# 0.8.59: choices a release retired. A saved settings document or a settings profile that holds
# one reads as its replacement (UserSettings._retired_settings); the writer's startup saves the
# converted document once and notes it in Activity (application/settings_conversions.py);
# settings.update refuses the retired choice with its replacement's name.
RETIRED_SETTING_VALUES: tuple[RetiredSettingValue, ...] = (
    # Deezer is not used for identification (its terms). Apple
    # alone is the nearest choice that still asks a store.
    RetiredSettingValue(
        "research_catalog_identity_evidence",
        "apple_deezer",
        "apple",
        "Deezer is not used to identify songs (its terms); Apple's song search still is.",
    ),
)


def retired_setting_values(values: Any) -> tuple[RetiredSettingValue, ...]:
    """The retired choices a settings mapping holds (none when ``values`` is no mapping)."""

    if not isinstance(values, dict):
        return ()
    return tuple(
        retired
        for retired in RETIRED_SETTING_VALUES
        if values.get(retired.field) == retired.retired
    )


# 0.8.58: the largest number a tag edit's batch size can name; None (Unlimited) has no limit.
TAG_EDITOR_BATCH_SIZE_MAX = 1_000_000
CONFIDENCE_REFIT_MINIMUM_FLOOR = 100
AUDD_DESKTOP_CONSENT_FIELDS = frozenset(
    {
        "commercial_recognition",
        "commercial_recognition_invoice_microunits",
        "commercial_recognition_spending_limit_microunits",
    }
)
# 0.8.62 (plugins that propose): the switches that guard what automation may do with plugins
# are changed only in desktop Settings, never through settings.update (a switch automation
# could turn back on would guard nothing).
PLUGIN_DESKTOP_ONLY_FIELDS = frozenset({"plugin_automation_installs", "plugins_developer_mode"})


def discogs_country_names(value: str) -> tuple[str, ...]:
    """The Discogs pressing countries of ``artwork_discogs_single_countries`` (0.7.71).

    Comma-separated names ("US, UK, Canada"), at most eight, each 1-40 letters, spaces, dots,
    apostrophes, ampersands or hyphens and named once (case ignored); empty is no preference.
    """

    names: list[str] = []
    for part in value.split(","):
        name = " ".join(part.split())
        if not name:
            continue
        if len(name) > 40 or not all(
            character.isalpha() or character in " .'&-" for character in name
        ):
            raise ValueError("A Discogs country is 1-40 letters (e.g. US, UK, Canada).")
        if name.casefold() in {existing.casefold() for existing in names}:
            raise ValueError(f"The Discogs country {name!r} is named twice.")
        names.append(name)
    if len(names) > 8:
        raise ValueError("At most eight Discogs countries may be preferred.")
    return tuple(names)


def composer_name_list(value: str) -> tuple[str, ...]:
    """The extra composer names of ``credit_model_composer_names`` (0.7.79).

    Names separated by commas or semicolons, or one per line (``name_lists``): at most 64, each
    1-80 characters without control characters and named once (case ignored); empty adds none.
    """

    names: list[str] = []
    for part in split_names(value):
        name = " ".join(part.split())
        if not name:
            continue
        if len(name) > 80 or any(ord(character) < 32 for character in name):
            raise ValueError("A composer name is 1-80 characters (e.g. Leroy Anderson).")
        if name.casefold() in {existing.casefold() for existing in names}:
            raise ValueError(f"The composer {name!r} is named twice.")
        names.append(name)
    if len(names) > 64:
        raise ValueError("At most 64 composer names may be added.")
    return tuple(names)


class AppSettings(BaseSettings):
    """Small versioned settings object for application bootstrap and provider credentials."""

    model_config = SettingsConfigDict(
        env_prefix=BEATNEAT_PREFIX,
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",
        frozen=True,
        strict=True,
        hide_input_in_errors=True,
    )

    schema_version: str = Field(default=PATH_VERSION)
    database_url: str | None = Field(default=None)
    acoustid_credential_ref: str | None = Field(default=None)
    acoustid_client_key: SecretStr | None = Field(default=None)
    acoustid_user_api_key: SecretStr | None = Field(default=None)
    musicbrainz_username: str | None = Field(default=None)
    musicbrainz_password: SecretStr | None = Field(default=None)
    fanarttv_credential_ref: str | None = Field(default=None)
    theaudiodb_credential_ref: str | None = Field(default=None)
    lastfm_credential_ref: str | None = Field(default=None)
    brave_search_credential_ref: str | None = Field(default=None)
    discogs_credential_ref: str | None = Field(default=None)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        sources = [
            source
            for source in (env_settings, dotenv_settings)
            if isinstance(source, EnvSettingsSource) and source.env_prefix == BEATNEAT_PREFIX
        ]
        check_settings_sources(*(source.env_vars for source in sources))
        for source in sources:
            source.env_vars = {
                name: value
                for name, value in source.env_vars.items()
                if not name.upper().startswith(LEGACY_PREFIX)
            }
        return init_settings, env_settings, dotenv_settings, file_secret_settings

    @classmethod
    def from_environment(cls) -> "AppSettings":
        """Read lightweight settings from environment variables without external I/O."""
        return cls()

    @field_validator(
        "acoustid_credential_ref",
        "fanarttv_credential_ref",
        "theaudiodb_credential_ref",
        "lastfm_credential_ref",
        "brave_search_credential_ref",
        "discogs_credential_ref",
    )
    @classmethod
    def _validate_credential_reference(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if value.startswith("keyring:") and len(value) > len("keyring:"):
            return value
        raise ValueError(
            "Provider credentials must be stored as keyring credential reference strings."
        )


def _default_junk_genres() -> tuple[str, ...]:
    from beatneat.domain.genre_policy import DEFAULT_JUNK_GENRES

    return DEFAULT_JUNK_GENRES


def _default_descriptors() -> tuple[str, ...]:
    from beatneat.domain.genre_vocabulary import DEFAULT_DESCRIPTORS

    return DEFAULT_DESCRIPTORS


def _default_content_labels() -> tuple[str, ...]:
    from beatneat.domain.genre_vocabulary import DEFAULT_CONTENT_LABELS

    return DEFAULT_CONTENT_LABELS


def _default_genre_restore_sources() -> list[Literal["musicbrainz", "backups", "mirrors"]]:
    return ["musicbrainz", "backups", "mirrors"]


def _default_genre_merges() -> tuple[str, ...]:
    from beatneat.domain.genre_vocabulary import DEFAULT_MERGES

    return DEFAULT_MERGES


class UserSettings(BaseModel):
    """Persisted operational preferences; credentials are references, never secret values."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    default_recursive: bool = True
    tool_sync_compare: Literal["both", "tags", "covers", "custom"] = "both"
    tool_deep_after: bool = False
    tool_folder_depth: Literal["here", "below", "library"] = "below"
    tool_check_final_frames: bool = True
    tool_check_duration_header: bool = True
    tool_check_flac_rebuild: bool = True
    tool_check_mp4_container: bool = True
    tool_check_hidden_songs: bool = False
    tool_trim_seconds: Literal[5, 10, 20] = 10
    tool_playlist_order: Literal["as_listed", "random", "field", "key_and_energy"] = "as_listed"
    scan_hidden_folders: bool = False
    default_library_location: str | None = None
    scan_batch_size: int = Field(default=500, ge=1, le=10_000)
    # 0.7.88: when a release changes which files a scan finds (a new format, other discovery
    # rules), the library roots need a rescan (application/library_coverage.py): "propose" shows
    # it (desktop notice, system.status); "automatic" also starts the rescan at the next idle
    # time.
    library_rescan_after_rule_change: Literal["propose", "automatic"] = "propose"
    # 0.7.88: propose a library coverage audit when the oldest whole scan of a library root is
    # older than this many days; 0 turns the check off. It only proposes.
    library_coverage_check_days: int = Field(default=0, ge=0, le=365)
    library_recent_changes_days: int = Field(
        default=LIBRARY_RECENT_CHANGES_DEFAULT_DAYS, ge=1, le=LIBRARY_RECENT_CHANGES_MAX_DAYS
    )
    library_recent_changes_include_outside: bool = False
    library_track_details_open: bool = True
    library_track_cover_thumbnails: bool = True
    # 0.8.61: what a plain click on a chart's bar, slice or point does in Analytics: open its
    # tracks in Library (open, default, as before 0.8.61), or select it (select; Ctrl+click,
    # Cmd+click on a Mac, adds more either way, and Enter, a double-click or the chart's menu
    # opens the selection). Only the desktop reads it.
    analytics_chart_click: Literal["open", "select"] = "open"
    # Genres over time (unreleased; application/genre_history): how a track with several genres
    # counts (split: each genre a share, so a year's shares add up; full: each genre in full),
    # when a genre outside the families counts as Other (when_alone: only on a track with no
    # other genre; always: beside the others), the year the charts start with (the original
    # release year, the release year tag, or the date the track joined the Library) and how
    # an artist's name is matched (variants: spellings that differ only in case, punctuation
    # or a leading "The" together; exact).
    genres_over_time_counting: Literal["split", "full"] = "split"
    genres_over_time_other: Literal["when_alone", "always"] = "when_alone"
    genres_over_time_year: Literal["original", "release", "added"] = "original"
    genres_over_time_artist_names: Literal["variants", "exact"] = "variants"
    # How the plays of several programs (Plex, JRiver, Kodi) combine in the genre charts: sum
    # (every program's plays added), highest (the largest count any one program has) or
    # per_source (each program shown beside the sum).
    genres_over_time_plays: Literal["sum", "highest", "per_source"] = "sum"
    # 0.8.64: whose Plex plays the genre charts count first:
    # empty for everyone in the Plex Home, else one account's name as Plex names it. Owned and
    # played can show another account; this computer's own (the accounts are its Plex server's).
    genres_over_time_plays_account: str = Field(default="", max_length=200)
    # 0.8.64: how often Read all plays again runs on its own,
    # so a play deleted in Plex stops counting: only when the owner chooses it (manual), every
    # week or every month (the default). It runs in the nightly window, by the program that
    # holds the writer lease, under the same rule as the button (application/plex_plays).
    plex_plays_read_all_again: Literal["manual", "weekly", "monthly"] = "monthly"
    duration_display: Literal["seconds", "minutes_seconds"] = "seconds"
    fingerprint_executable: str = "fpcalc"
    automatic_fingerprinting: bool = False
    # 0.7.87: library.fingerprint.missing fingerprints the whole library in one paced run. These
    # are the folders whose files the run leaves out: a folder name ("Audio Books", matched as any
    # folder of a path, ignoring case) or a folder path. Empty: every file.
    fingerprint_skip_folders: list[str] = Field(default_factory=list, max_length=64)
    # 0.7.87: the files of one chunk of the run (each chunk is admitted to the research lane as
    # a library.fingerprint of exactly its paths, so a write of other files runs beside it) and
    # how many fpcalc processes run at once (default 8 since 0.8.36, as fpcalc
    # on the gigabit share peaked at 8 processes, 20.2 files/s against 12.4 with 3).
    fingerprint_run_chunk_size: int = Field(default=256, ge=16, le=1_000)
    fingerprint_run_workers: int = Field(default=8, ge=1, le=8)
    full_auto_processing_enabled: bool = False
    full_auto_album_move_undo: bool = False
    full_auto_media_server_history: Literal["review", "change_anyway"] = "review"
    full_auto_cue_sheets: Literal["review", "change_anyway"] = "review"
    confirm_full_auto_processing: bool = True
    full_auto_reviewed_metadata: Literal["protect", "suggest", "automatic"] = "protect"
    # Moderate evidence: write the fields the evidence supports and keep (lock) the uncertain
    # ones, or hold the whole track for Review (hold_track).
    full_auto_moderate_evidence: Literal["apply_confident_fields", "hold_track", "skip"] = (
        "apply_confident_fields"
    )
    # 0.8.x (unreleased; example: "There's a Kind of Hush" under a Various Artists
    # compilation): after an identity-only write that kept the file's album while
    # research proposed another album the album-choice rules choose, the proposal of that
    # album goes back to Review (review: never written automatically; Full Auto may then take
    # it under its usual rules) or is only listed by review.approval_divergence.audit
    # (audit_only).
    kept_release_follow_up: Literal["review", "audit_only"] = "review"
    # Track/disc numbers when an approval changes the album: the new release's own positions,
    # otherwise clear (default) or keep the old (usually compilation) numbers; or always keep.
    album_change_track_numbers: Literal["release_or_clear", "release_or_keep", "keep"] = (
        "release_or_clear"
    )
    # 0.7.65: a track Full Auto holds (a reviewer's decision stands, Verified correct as is, a
    # kept source version, a provider retry, ...) that has an explicit artwork_choices cover gets
    # that cover as a cover-only write (the artwork.embed path, scope exact); its tags are
    # untouched and the hold stays. Never for damaged or changed sources, refused writes,
    # recovery capacity, a release kept whole or keep_current. Off: such a cover is reported
    # (artwork_choice_not_applied, track_held) and not embedded.
    full_auto_reviewed_cover_on_held_tracks: bool = True
    # 0.7.69: a reviewed cover (artwork_choices with an image_url and its reviewed SHA-256) is
    # fetched and checked when Full Auto previews the batch, and the accepted bytes are kept in
    # the reviewed-cover store (keyed by SHA-256, in the data folder); a later fetch that fails
    # or serves other bytes uses the stored ones. A reviewed cover fetched and checked at a
    # write or an artwork.embed preview is stored too. Off: nothing is fetched before the write
    # and nothing is stored.
    full_auto_reviewed_cover_store: bool = True
    # 0.7.69: when a reviewed cover still cannot be obtained (the fetch fails or the bytes do not
    # match the review), the approved album and tags are written anyway and a cover-only retry is
    # left (cover_retry_pending; artwork.cover_retries.* runs it). Off: an album change whose
    # reviewed cover fails is deferred.
    full_auto_reviewed_cover_retry: bool = True
    # 0.7.83: the preferred minimum of a reviewed cover's short side (Full Auto's
    # artwork_choices, a held track's cover, a cover retry, artwork.cover_only), so a pinned
    # thumbnail (Discogs' 150 x 150 uri150 images, for example) is not embedded as an album
    # cover. What happens below it is reviewed_cover_below_minimum. 0: no minimum.
    reviewed_cover_min_pixels: int = Field(default=300, ge=0, le=3000)
    # 0.7.86: a small cover is better than none. A reviewed cover under
    # reviewed_cover_min_pixels is embedded when no larger rendition of the same image and no
    # other acceptable front at or above the minimum was found (allow_when_no_larger; reported
    # cover_below_preferred_size, marked in the journal for a later upgrade), refused (refuse)
    # or always embedded (always_allow). A pin with allow_small true is embedded under
    # allow_when_no_larger too.
    reviewed_cover_below_minimum: Literal["allow_when_no_larger", "refuse", "always_allow"] = (
        "allow_when_no_larger"
    )
    # 0.7.83: a reviewed Discogs thumbnail URL (i.discogs.com, at most 150 px a side) is replaced
    # by the full image of the same stored Discogs image when this process's discovery evidence
    # has it (artwork_choice_source discogs_full_size; the thumbnail's SHA-256 no longer binds).
    # Off: the thumbnail is fetched as named (and refused when it is under the minimum).
    reviewed_cover_discogs_full_size: bool = True
    # 0.7.85: Discogs' image proxy answers one signed URL with other bytes by the request's
    # Accept header, so a reviewed Discogs pin can fail "does not match the reviewed artwork
    # SHA-256". When a reviewed Discogs pin's SHA-256 does not match the tool's download, the
    # same signed URL is fetched again with the Accept headers a reviewer's client sends; when
    # one returns exactly the reviewed bytes and the tool's download is pixel-equivalent to
    # them, the pin is accepted (reviewed_cover_match discogs_same_url_variant). Off: such a pin
    # needs the viewed image's perceptual_hash.
    reviewed_cover_discogs_same_url: bool = True
    # 0.7.92: stores such as Deezer and Apple can serve the same picture in other bytes on a
    # later fetch. A download whose SHA-256 is not the pin is accepted when it is the pinned
    # picture by its difference hash, compared with the references of the pinned bytes (a
    # preview held with the pinned bytes, the reviewed-cover store's copy, the pin's own
    # perceptual_hash) and the tool's own record of them (a discovery preview's fingerprint kept
    # 12 hours, the fingerprint a reviewer decision or a cover retry recorded), when the size is
    # the same, the dHash within 4 bits and a 32 x 32 grey sample within 6 levels
    # (reviewed_cover_match perceptual_reencoded) (perceptual_match); exact_bytes: only the
    # reviewed bytes themselves (the download, its embedded rendition or the store's exact
    # copy), nothing accepted by its picture (no Discogs variant, no other Cover Art Archive
    # rendition either).
    reviewed_cover_reencoded_pin: Literal["perceptual_match", "exact_bytes"] = "perceptual_match"
    # 0.7.92: one Cover Art Archive rendition can fail (HTTP 500 for -1200.jpg, say) while the
    # same image's other renditions and its original answer. When a pinned Cover Art
    # Archive rendition answers 404/410, 5xx or fails in transport, the same image's original is
    # tried first, then its 1200, 500 and 250 px renditions (never the failed one), and the first
    # whose difference hash is the pinned picture's is embedded (reviewed_cover_match
    # caa_rendition_fallback, with the pinned URL, its failure and the URL used); a failed pinned
    # rendition is tried after its siblings for six hours and by its cover retry
    # (other_renditions); pinned_url_only: only the pinned URL (or the store's exact copy), the
    # cover is otherwise left for a cover retry.
    reviewed_cover_caa_rendition_fallback: Literal["other_renditions", "pinned_url_only"] = (
        "other_renditions"
    )
    # 0.7.94: some Cover Art Archive originals are tens of megabytes and cannot be decoded
    # safely, which would fail every row pinned to them. "pinned_rendition" still asks for the
    # original first (the size rule), and one too large or unsafe to decode falls back to the
    # image's renditions in turn, the one whose SHA-256 is the pin, every time; the failed
    # original is remembered (FailedRenditions), so later rows ask for the renditions first and
    # the larger-rendition step does not download it again; "drop": one too large to decode is
    # replaced by the discovery's preview when it holds one or the candidate is dropped.
    reviewed_cover_caa_large_original: Literal["pinned_rendition", "drop"] = "pinned_rendition"
    # 0.7.94: a cover retry must not leave a file carrying another album's front.
    # "perceptual_check" compares each retried file's embedded front with its pin after a cover
    # retry (its SHA-256, else the pinned picture's perceptual hash) and keeps a retry whose
    # front is another picture pending and reported; "off": no check.
    cover_retry_verification: Literal["perceptual_check", "off"] = "perceptual_check"
    # 0.7.86: representative covers for tracks whose release has no original
    # cover anywhere (artwork.discover_representative). The searched kinds and their order:
    # artist_album (the act's own album closest in time), artist_photo (a picture of the act),
    # keyword_image (a free-licensed Wikimedia Commons image of what the words name).
    representative_cover_kinds: list[str] = Field(
        default_factory=lambda: list(DEFAULT_SEARCHED_KINDS), max_length=3
    )
    # 0.7.86: a locally generated text cover of the album and artist is offered last.
    representative_cover_generated: bool = True
    artwork_show_posters_enabled: bool = False
    # 0.7.95, rule (ck): a representative cover first avoids a film or TV tie-in image or
    # another person's picture (another of the act's own covers, an artist photo, a
    # free-licensed keyword image), and uses the act's tie-in cover only when nothing else is
    # found (avoid_tie_in); or the nearest candidate first, tie-in or not (nearest_first).
    representative_cover_tie_in: Literal["avoid_tie_in", "nearest_first"] = "avoid_tie_in"
    # 0.7.90: what a generated text cover shows: the album (or title) with the artist and year
    # (album_and_artist), the artist alone (artist_only: one cover an act's loose tracks can
    # share; the file's title is never used), or the album alone with its year (album_only).
    # artwork.discover_representative's generated_text overrides it per call.
    representative_generated_cover_text: Literal[
        "album_and_artist", "artist_only", "album_only"
    ] = "album_and_artist"
    # 0.7.86: the Wikimedia Commons licences a representative image may have: every free
    # licence (free), no share-alike licence (free_no_share_alike), public domain and CC0 only.
    representative_cover_license: Literal["free", "free_no_share_alike", "public_domain"] = "free"
    # 0.7.86: Full Auto embeds a representative cover only through a reviewer's pin
    # (pins_only, default: never automatic), never (never: even a pinned one waits), or by
    # itself when no original cover was found for a track it writes (automatic_when_none).
    full_auto_representative_covers: Literal["pins_only", "never", "automatic_when_none"] = (
        "pins_only"
    )
    # 0.7.69: a Various Artists original (a soundtrack or compilation that was the song's first
    # release) whose tags already equal the release of its Review or rank-1 candidate,
    # look-alike punctuation, quotes, case and "Vol."/"Volume" folded and the date within one
    # day of the candidate's original date (or the same year when either is only a year), is
    # settled as "Verified correct as is". Off: only an exact match of the tags settles it.
    full_auto_verify_va_originals: bool = True
    # 0.7.69: Full Auto's automatic, confident and identity routes never write or keep a
    # recognized chart/DJ/promo compilation series album (Promo Only, Now That's What I Call...,
    # Billboard, Hits of..., Totally Hits, Kidz Bop, Ministry of Sound, Top of the Pops, Jukebox
    # Hits, DJ mixes) or a Various Artists compilation release (unless research proved it the
    # song's original) as the track's album, nor change the album away from such a series while
    # its generic sleeve stays embedded; those tracks are held for Review. A reviewer's approval
    # is written as it stands. Off: Full Auto's routes may write such albums.
    full_auto_hold_compilation_albums: bool = True
    # 0.7.69: an automatic write of a single as the track's album needs research's proof that no
    # album carries the song (the single-only marker); otherwise the track is held for Review, so
    # a single is not written as the album of a song an album also carries. Off: no such proof is
    # needed.
    full_auto_single_album_proof: bool = True
    # 0.7.70: Full Auto follows the durable reviewer decisions of each track
    # (review.decisions.record, review.keep): a keep is settled as reviewed and a hold is left
    # alone, nothing written; a candidate decision (a MusicBrainz release) or a values decision
    # becomes the track's manual approval on its current research and is written as it stands;
    # a decision already written that the file still carries is not written again. Off: Full
    # Auto ignores the decisions (they are still recorded and listed). A rejected release is
    # never approved automatically either way.
    reviewer_decisions_in_full_auto: bool = True
    # 0.7.71 (replaces the retired reviewer_decision_stale_holds, which held by default): what
    # Full Auto does with a track whose decision no longer fits (the audio changed, the kept
    # tags changed, the release is no longer among the evidence, the written values are gone).
    # "ordinary": the track takes Full Auto's ordinary route and the decision is reported stale
    # (item reviewer_decision, a warning, reviewer_decision_stale_not_held_count);
    # "ordinary_attention": the same, and the track requires attention; "hold": the track is
    # held for the reviewer (outcome reviewer_decision_stale). A saved document or profile that
    # names the retired field is read by _retired_settings below, and this default applies.
    reviewer_decision_stale_route: Literal["ordinary", "ordinary_attention", "hold"] = "ordinary"
    # 0.7.71: a decision whose release research has not offered yet (research incomplete) is
    # an attention item (outcome reviewer_decision_pending). Off: the track is left alone
    # quietly until research offers the release.
    reviewer_decision_pending_attention: bool = False
    # 0.7.70: a track's reviewed cover decision is its Full Auto artwork choice when the batch
    # names none (bound by the preview's confirmation). Off: only artwork_choices count.
    reviewer_decision_covers_in_full_auto: bool = True
    # 0.7.70: when research runs again for a track a reviewer kept, or whose written decision
    # the file still carries, its new proposals are closed instead of sending the track back to
    # Review, and research is not repeated while the file is unchanged. Off: the new proposals
    # are reviewed again.
    reviewer_decisions_close_research: bool = True
    # 0.7.70: a held track's reviewed cover (artwork_choices) or a cover-only retry whose file
    # has no current Review candidate is written as a candidate-free cover-only write
    # (artwork.cover_only: the same image checks, backup, verification, journal and Undo, scope
    # exact). Off: such a cover is excluded (no_review_candidate).
    full_auto_cover_only_without_candidate: bool = True
    # 0.7.70: after a Full Auto batch moved tracks off a compilation album (a chart/promo series
    # or a Various Artists album), the folder images of their now mixed-album folder that show
    # no album of the folder (no track's embedded cover) are the compilation's sleeve, which
    # Plex shows as every album's poster: they are moved to managed recovery
    # (library.folder_art.restore undoes it) and the albums' posters are checked again. Never in
    # the manual lane, never an image an album of the folder still carries, never without a
    # backup folder. Off: such folders are only reported (folder_art_attention).
    full_auto_quarantine_compilation_folder_art: bool = True
    # 0.7.71: a held track whose source is a live or remix album and whose research proposed
    # another recording of the song keeps its current tags (outcome kept_source_version).
    # Off: such tracks stay in Review.
    full_auto_keep_live_remix_sources: bool = True
    # 0.7.71: a held track is settled "Verified correct as is" when its folder holds at least
    # this many tracks of its album, all with one album artist (default three).
    full_auto_album_folder_min_tracks: int = Field(default=3, ge=2, le=20)
    media_server_jellyfin: MediaServerConnection = Field(default_factory=MediaServerConnection)
    media_server_emby: MediaServerConnection = Field(default_factory=MediaServerConnection)
    media_server_navidrome: NavidromeConnection = Field(default_factory=NavidromeConnection)
    media_server_lidarr: MediaServerConnection = Field(default_factory=MediaServerConnection)
    # 0.8.63 (JRiver Media Center, phase 1 "Keep up with moves"): the Media Network connection
    # (machine-local, like the other servers), and the self-signed certificates the owner
    # approved once for a media server's HTTPS address (answer C5; machine-local; pinned by
    # SHA-256, never a certificate authority).
    media_server_jriver: JRiverConnection = Field(default_factory=JRiverConnection)
    media_server_trusted_certificates: list[TrustedCertificate] = Field(
        default_factory=list, max_length=16
    )
    # 0.8.63: with_apply: JRiver's lines join each Apply's follow-up and are sent right after
    # the write; on_request (the default until the real-install check passes): they wait for
    # Settings, Tools or media_servers.waiting.send.
    jriver_update_mode: Literal["on_request", "with_apply"] = "on_request"
    # 0.8.63: a moved file's JRiver entry: point (keep the entry, its history and playlist
    # places), import_and_carry (carry its rating and plays to the new entry, sent after
    # JRiver's own Auto-Import lists it; BeatNeat asks for no import) or report.
    jriver_moved_files: Literal["point", "import_and_carry", "report"] = "point"
    # 0.8.64 (phase 2): which JRiver fields go from an old entry to a new one when it can't be
    # pointed over, and from a removed duplicate copy's entry to the kept copy's: history
    # (Rating, Number Plays and Last Played) or also_own_fields (also the owner's own fields
    # named in jriver_own_fields). An own field is written only when JRiver's field list has it
    # and does not save it in file tags, never one of JRiver's own or a tag field, and only
    # into an empty value.
    jriver_history_to_carry: Literal["history", "also_own_fields"] = "history"
    # 0.8.64: the owner's own JRiver fields, comma-separated (at most 16 names).
    jriver_own_fields: str = ""
    # 0.8.64: a removed duplicate copy's old JRiver entry, once its history was carried: keep
    # (the default: every new kind of write is opt-in) or remove (File/Delete without a mode,
    # only when the copy went to managed recovery, its file is gone from that path and the
    # entry holds no playlist place; it waits until the JRiver build is verified).
    jriver_old_entries: Literal["keep", "remove"] = "keep"
    # 0.8.63 (answer C2): the read-only copy of each program's ratings and plays for the mapped
    # folders, daily at 03:00, weekly (Sundays at 03:00) or off.
    media_server_history_copy: Literal["daily", "weekly", "off"] = "daily"
    # 0.8.63: how many requests a second BeatNeat sends to JRiver and to each Kodi device;
    # Settings offers 5, 20 and 50.
    media_server_request_pace: int = Field(default=20, ge=5, le=50)
    # 0.8.63 (Kodi, phase 1 "Keep up with moves"): one connection per Kodi device
    # (machine-local, like the other servers). Devices that share one MySQL or MariaDB library
    # are recognised and written through the first one only.
    media_server_kodi: list[KodiConnection] = Field(default_factory=list, max_length=8)
    # 0.8.63: with_apply: Kodi's lines are sent right after each verified write (once the
    # real-install check passes); on_request (the default): they wait for Settings, Tools or
    # media_servers.waiting.send.
    kodi_update_mode: Literal["on_request", "with_apply"] = "on_request"
    # 0.8.63: Kodi also scans the folder a moved file left, so its old song goes at once.
    kodi_scan_old_folders: bool = True
    # 0.8.63: Kodi forgets a moved file's history; carry gives the new song its rating, plays
    # and last-played time back.
    kodi_carry_history: Literal["carry", "off"] = "carry"
    # 0.8.63 (answer K3): ratings go to Kodi's user rating (the listener's own, which Kodi also
    # reads from file tags); rating holds scraped ratings.
    kodi_rating_field: Literal["userrating", "rating"] = "userrating"
    # 0.8.63 (answer K5): Kodi's Clean runs only on request, from Tools, with a preview, and
    # only while every mapped folder and Kodi music source is reachable.
    kodi_clean: Literal["on_request", "never"] = "on_request"
    # 0.8.63 (answer K6): after a cover write, Kodi's cached picture of it is dropped.
    kodi_refresh_covers: bool = True
    plex_enabled: bool = False
    plex_music_nfo_enabled: bool = False
    plex_server_url: str = "http://localhost:32400"
    plex_credential_ref: str | None = None
    plex_library_key: str | None = None
    plex_windows_root: str | None = None
    plex_server_root: str | None = None
    plex_sync_mode: Literal["manual", "automatic", "prepare"] = "manual"
    plex_nightly_followup: bool = True
    plex_refresh_metadata: bool = True
    plex_empty_field_policy: Literal["preserve_plex", "review_plex", "clear_plex"] = "preserve_plex"
    # 0.7.45: before a file is renamed, replaced or removed, record the static Plex playlist
    # entries of its item, then give each entry to the successor file's item at the same place.
    plex_playlist_carry: bool = True
    plex_playlist_refresh_existing: bool = False
    plex_playlist_repeat_write_enabled: bool = False
    plex_playlist_repeat_keep: Literal["first", "last"] = "first"
    # 0.8.x (unreleased): before a file is renamed or moved, record its Plex item's rating,
    # plays, collections, labels and user-edited moods and genres, and give them to the new
    # item once Plex indexes it (carry), or leave Plex to keep them only for a same-guid
    # match (off).
    plex_rename_user_data_carry: Literal["carry", "off"] = "carry"
    # 0.8.37 (part LA): when a write moves a file to another folder (a Review Apply, a Bulk
    # Apply, a rename), Plex is also asked to scan the folder it left, so the old item (and its
    # playlist entry) goes now instead of at another scan of that folder (on); off: only the new
    # folder is scanned. Only with plex_sync_mode automatic.
    plex_rescan_former_folders: bool = True
    # 0.7.58: a Plex read (a JSON GET: tracks, albums, artists, playlists, status) that Plex does
    # not answer (a timeout, a refused or reset connection, HTTP 429/502/503/504) is sent again,
    # up to this many times in all, after 2, 4, 8 and at most 15 s. Plex is briefly busy while it
    # rescans the files a batch changed, and a batch check or sync would otherwise fail. 1 sends
    # each read once. Writes to Plex are never retried.
    plex_read_retry_attempts: int = Field(default=4, ge=1, le=10)
    # 0.7.58: the retry window of one operation, from its first unanswered read: no retry starts
    # after it, and later unanswered reads of the operation fail at once. 0 never retries.
    plex_read_retry_seconds: int = Field(default=120, ge=0, le=900)
    # 0.7.59: a batch writer's wait for Plex to index the files it renamed (the targeted folder
    # scans, one per folder, which Plex runs one after another, a few seconds each and often
    # dozens per batch) goes on past its five-minute bound for as long as Plex indexed one of
    # them within this many seconds, instead of giving up while Plex is visibly working and
    # requesting a full-library scan. 0 keeps the five-minute bound. Only waits that watch the
    # new Plex items (one cheap listing per probe) are extended.
    plex_scan_progress_wait_seconds: int = Field(default=120, ge=0, le=900)
    # 0.7.59: the longest such an extended wait goes on in all.
    plex_scan_wait_max_seconds: int = Field(default=1800, ge=300, le=7200)
    # 0.7.69: a Plex scan wait (a batch's wait for Plex to index the files it renamed, and the
    # regroup settle) also ends once Plex reports no scan activity for the library
    # (GET /activities, ``library.update.section``), confirmed for a few seconds, instead of
    # waiting for the library-wide refreshing flag that a busy library keeps set for minutes
    # (most waits would otherwise run to the 300 s bound). Only after this server has seen Plex
    # report a scan activity; otherwise, and with this off, the flag decides.
    # The bounds above still apply.
    plex_scan_end_on_activity: bool = True
    # 0.7.69: when at least this many sibling folders of one parent need a Plex scan, the
    # parent is scanned once instead (Plex runs folder scans one after another, about 2.5 s
    # each). Never a saved library root or the Plex root, nor a folder above them; 0 scans each
    # folder.
    plex_scan_parent_min_siblings: int = Field(default=3, ge=0, le=64)
    # 0.7.69: ... and only a parent with at most this many subfolders (a parent scan visits
    # every subfolder).
    plex_scan_parent_max_subfolders: int = Field(default=40, ge=2, le=500)
    # 0.7.82: the built-in Plex check (plex.check, plex.check.resync.*, plex.misfiled.audit,
    # plex.check.folder; automation/plex_check_operations.py).
    # Compare the embedded cover with Plex's poster (perceptual hash); off: tags only.
    plex_check_artwork: bool = True
    # A path that is no Library file now is followed through the Library's path history to the
    # file it became (a selection made before a rename); off: such a path is not_in_inventory.
    plex_check_follow_renames: bool = True
    # A Various Artists original by decision (its first release is a soundtrack or compilation)
    # whose album artist tag is Various Artists is correct under Plex's Various Artists; off:
    # such tracks are reported misfiled for a reviewer.
    plex_check_va_originals_correct: bool = True
    # How similar (percent) a Plex artist name must be to a tag's name to count as the same act
    # ("Brandy and Monica" / "Brandy & Monica"); default 60.
    plex_check_misfile_similarity: int = Field(default=60, ge=30, le=100)
    # Also read every checked folder's other Plex tracks (one query per folder, at most 256) to
    # find album splits with tracks the check was not given; off: only the checked tracks.
    plex_check_album_siblings: bool = False
    # The paced re-sync (plex.check.resync.execute): files per batch (whole folders), the pause
    # between batches, the most files one preview selects, whether files Plex does not list are
    # re-synced by default (their folders get a targeted scan) and whether the files are checked
    # again afterwards.
    plex_check_resync_batch_size: int = Field(default=256, ge=1, le=1_000)
    plex_check_resync_pause_seconds: int = Field(default=30, ge=0, le=900)
    plex_check_resync_max_paths: int = Field(default=5_000, ge=1, le=100_000)
    plex_check_resync_not_in_plex: bool = True
    plex_check_resync_verify: bool = True
    # 0.7.82: tool-planned batches (automation/batched_operations.py).
    # Tracks per planned Full Auto batch (an album is never split; one of up to 256 tracks gets
    # a batch of its own). Default 128.
    full_auto_batch_size: int = Field(default=128, ge=1, le=256)
    # 0.7.94: a batch otherwise spends much of its time on Plex after its last write.
    # "overlap_next_batch" lets the next batch of a planned run write while the earlier batch's
    # Plex work (the renamed lane, the regroup settle, the delayed re-checks, the playlist
    # carry) finishes on a worker, when the two batches share no folder; "blocking": each batch
    # finishes its Plex work before the next one starts.
    full_auto_plex_tail: Literal["overlap_next_batch", "blocking"] = "overlap_next_batch"
    # 0.7.94: without a memo each written file is hashed several times over the network. The
    # confirmation preview of a Full Auto batch takes each file's SHA-256 and its tag-write
    # rehearsal from the plan's preview when the file's size and modification time are unchanged
    # ("size_mtime_memo"), or reads and rehearses every file again ("rehash"). The transaction
    # still verifies the file's hash before it promotes a write.
    full_auto_preview_identity_reuse: Literal["size_mtime_memo", "rehash"] = "size_mtime_memo"
    # Groups and files per planned duplicates-removal batch (whole albums never split).
    duplicates_batch_max_groups: int = Field(default=256, ge=1, le=256)
    duplicates_batch_max_files: int = Field(default=1_024, ge=2, le=1_024)
    # 0.7.87: mixed folders and large collections can link tens of thousands of files into one
    # duplicates component, which would otherwise be set aside silently. A component larger
    # than one batch (1,024 files, 256 groups) is split along its whole albums into batches of
    # its own (split_by_album; no album is ever split), or not planned (refuse).
    duplicates_batch_oversized: Literal["split_by_album", "refuse"] = "split_by_album"
    # 0.7.87: a duplicate group whose albums land in different batches of a split component is
    # refused and its files held in every batch: never grouped, kept or removed, so the albums
    # holding them stay whole (refuse), or each batch plans the part it holds and removes a copy
    # only for a copy kept in the same batch (plan_parts).
    duplicates_batch_split_groups: Literal["refuse", "plan_parts"] = "refuse"
    # Removals per batch of the bulk managed-recovery restore (whole folders per batch).
    recovery_restore_batch_size: int = Field(default=256, ge=1, le=1_000)
    # A restore of single removals (operation_ids) takes the album's other removals of the same
    # run too, so a restored album is whole; off: exactly the named removals.
    recovery_restore_whole_albums: bool = True
    # A bulk restore re-synchronizes the restored files with Plex in paced batches by default.
    recovery_restore_plex_sync: bool = True
    # An item refused for the same reason as last time (unchanged since) is skipped by the next
    # plan instead of filling its batch again; retry_refused takes such items in once.
    batch_skip_standing_refusals: bool = True
    # How long a refusal is remembered (from when it was last seen).
    batch_refusal_memory_days: int = Field(default=30, ge=1, le=365)
    # A batch that fails (an error, not a refusal or a change since the preview) stops the
    # planned run ("stop", default); "continue" records it and runs the next batch.
    batch_failure_policy: Literal["stop", "continue", "stop_file", "skip", "pause"] = "stop"
    batch_failure_limit: int = Field(default=3, ge=1, le=10_000, strict=True)
    # 0.7.70: Full Auto checks the album posters it changed a second time, one more settle delay
    # after the first delayed check, and re-synchronizes any Plex put back (a few posters still
    # differ after the first check, and one more plex.sync fixes them). Off: one delayed check.
    plex_second_poster_recheck: bool = True
    # 0.7.71: after its edits a Plex sync merges the album containers it split itself (the
    # exact cohort of its tracks, and its own same-folder artifacts; journaled and verified, no
    # automatic Undo). 0.9.9: and the containers Plex had before only when the confirmed
    # comparison lists them, or in a sync without that confirmation when they share one folder
    # (``MergeableSplits``). Off: the splits are only reported (merge_disabled).
    plex_merge_sync_album_splits: bool = True
    # 0.7.62: Plex artist repair (plex.artists.*). A repaired item's title (and a sort title it
    # sets) is locked, so the online agent does not rename the item back on a refresh (an agent
    # can name a "Jay<U+2010>Z" item "JA<U+0178>-Z" while every file is tagged "Jay<U+2010>Z").
    # Off: the title is set unlocked and the agent may change it again.
    plex_artist_repair_lock_titles: bool = True
    # 0.7.62: before an item that holds only another act's tracks is named after them, its online
    # agent match (which names the other act: "Dan O'Day" for Alan O'Day's songs) is removed.
    # Off: the match, its poster and biography stay and only the title is set.
    plex_artist_repair_unmatch_contradicting: bool = True
    # 0.7.62: tracks Plex files under an item that names another act are re-filed by their tags
    # (album artist and album, as plex.sync sends them). Off: such items are only reported.
    plex_artist_repair_refile_tracks: bool = True
    # 0.7.62: tracks credited to a joint credit that shares an act with the item's title
    # ("Lil Peep & XXXTENTACION" under "Lil Peep", "Neil Young & Crazy Horse" under "Neil
    # Young"): "leave" keeps Plex's grouping (Plex files a collaboration under one of its acts),
    # "refile" re-files them by their tags like any other act.
    plex_artist_repair_joint_credits: Literal["leave", "refile"] = "leave"
    # 0.7.63: a duplicate Plex artist item merges into the artist's primary item
    # (plex.artists.merge) only when every one of its tracks is a file whose album-artist tag
    # is the canonical spelling: Plex groups tracks by that tag and could split the others off
    # again (the artist-name unification writes the tags and merges). Off: tracks of the same
    # artist identity under another spelling merge too.
    plex_artist_merge_require_canonical_tags: bool = True
    # 0.7.65: when the artist-name authority has no canonical spelling for an artist
    # (identity_needs_decision) and exactly one of its duplicate Plex items is agent-matched
    # (a plex:// or mbid:// guid) while the other items hold only that artist's tracks, the
    # matched item's title is the canonical spelling of the merge (the Plex name, as
    # artist_name_canonical_source=plex). Off: such artists are refused.
    plex_artist_merge_agent_match_canonical: bool = True
    # 0.7.68: the spelling of a duplicate artist two or more of whose
    # Plex items are agent-matched under different spellings ("5th Dimension" beside "The 5th
    # Dimension"): "musicbrainz" (default) the agent-matched item's title that matches the
    # artist's MusicBrainz name as the tool stores it (no live lookup; several MusicBrainz
    # artists or no agreeing title: review); "most_tracks" the title of the agent-matched item
    # holding the most of the artist's tracks (a tie: review); "review" never picks.
    plex_artist_merge_multi_match_spelling: Literal["musicbrainz", "most_tracks", "review"] = (
        "musicbrainz"
    )
    # 0.7.85: Plex can return several Various Artists items that belong in one group. After a
    # Plex sync (plex.sync, plex.check.resync and every writer's post-write sync), a Plex artist
    # item the sync left that is titled Various Artists (in any language) or matched to
    # MusicBrainz's Various Artists is merged into the library's primary Various Artists item at
    # once, journaled and verified. Off: such items stay until plex.artists.various.consolidate.
    plex_various_artists_after_sync: bool = True
    # 0.7.89: who owns a Various Artists album in Plex, so the tracks of one compilation do not
    # split into separate albums of the same name and cover. enforce: a file whose album-artist
    # tag is Various Artists (any language), or empty with the compilation flag set, is filed
    # under Various Artists by plex.sync (and every post-write sync), the Plex check reports one
    # filed under another artist as va_split and plex.various_artists_splits.* repairs the
    # library. allow_track_artist: plex.sync files such a track under its track artist and the
    # check accepts it.
    plex_various_artists_tag_authority: Literal["enforce", "allow_track_artist"] = "enforce"
    # 0.7.90: raw compilation tags (a hits collection's, for example) often belong to tracks of
    # an artist's original album, which should not fall under the Various Artists grouping.
    # This decides which Various Artists-tagged tracks the split repair
    # (plex.various_artists_splits.*) and the post-write syncs' enforce rule file under Various
    # Artists. decided_only: a track whose Various Artists album artist BeatNeat wrote or a
    # reviewer verified, a Various Artists original research decided, or one of the convention
    # albums (plex_various_artists_convention_albums: Comedy, Test Tones); every other Various
    # Artists-tagged track is reported as "needs research" and left where Plex has it. all:
    # every Various Artists-tagged track.
    plex_various_artists_split_repair_scope: Literal["decided_only", "all"] = "decided_only"
    # 0.7.90: the convention albums filed under Various Artists by design
    # (album titles, comma-separated; decided under the decided_only scope whatever wrote them).
    plex_various_artists_convention_albums: str = ", ".join(DEFAULT_CONVENTION_ALBUMS)
    acoustid_enabled: bool = False
    acoustid_contributions_enabled: bool = False
    acoustid_credential_ref: str | None = None
    musicbrainz_enabled: bool = True
    wikidata_release_corroboration_enabled: bool = True
    online_lookup_enabled: bool = False
    # The rate of the providers without a rate of their own (Cover Art Archive, Wikidata,
    # Discogs, Fanart.tv, TheAudioDB, Last.fm, Brave Search), never above each provider's own
    # maximum. Validated 0.1-3.0 like the desktop control.
    provider_requests_per_second: float = Field(default=1.0, ge=0.1, le=3.0)
    # 0.7.69: per-provider rates, so the global rate above does not also cap MusicBrainz,
    # Deezer, Apple iTunes and AcoustID (Deezer and iTunes allow 2/s, AcoustID 3/s). Each is
    # bounded by the provider's own limit; MusicBrainz's documented limit is 1 request per
    # second.
    musicbrainz_requests_per_second: float = Field(default=1.0, ge=0.1, le=1.0)
    # 0.9.10: whether Deezer is asked at all (covers, artist pictures, Deep Research).
    deezer_enabled: bool = True
    deezer_requests_per_second: float = Field(default=2.0, ge=0.1, le=2.0)
    # 0.8.36 (part RC): Apple documents about 20 searches a minute for its public catalog, so the
    # default is 0.3 a second (18 a minute); up to 2.0 stays allowed for a saved choice.
    itunes_requests_per_second: float = Field(default=0.3, ge=0.1, le=2.0)
    acoustid_requests_per_second: float = Field(default=3.0, ge=0.1, le=3.0)
    # 0.7.90: the share of a provider's rate (MusicBrainz's one request a second ...) batch
    # research gets while other callers wait for the same provider too (artwork discovery,
    # representative and cover searches, other operations). A request a person waits for (a
    # single interactive search) goes first. 50: research and the others take turns; 80:
    # research four of every five requests; 20: the others four of every five. The wait of each
    # caller is reported (system.activity, provider_limiters). Without a share, a Deep Research
    # chunk can take twice as long or more while artwork discovery runs.
    provider_rate_research_share: int = Field(default=50, ge=10, le=90)
    cache_ttl_days: int | None = Field(default=30, ge=1, le=3650)
    # 0.7.69: how long a MusicBrainz lookup by a fixed id (a recording, a release group's
    # editions, dates, tracklists) stays reusable; searches keep cache_ttl_days. A recording or
    # release group by MBID rarely changes, so a 30-day expiry would refetch much of the cache
    # for nothing. With cache_ttl_days unlimited these never expire either.
    musicbrainz_fixed_id_cache_days: int = Field(default=180, ge=1, le=3650)
    # ---- An optional self-hosted MusicBrainz mirror (machine-local) ----
    # The base URL of a MusicBrainz server mirroring the public database (musicbrainz-docker:
    # "http://localhost:5000"; "/ws/2" is added when missing); empty is musicbrainz.org. Plain
    # http:// only for this computer (localhost, 127.0.0.1, ::1), https:// elsewhere on the
    # network. Every MusicBrainz web-service request then goes to the mirror at
    # musicbrainz_mirror_requests_per_second; the public service's one request per second
    # (musicbrainz_requests_per_second) applies only to musicbrainz.org. The cache is shared.
    musicbrainz_mirror_url: str | None = Field(default=None, max_length=512)
    musicbrainz_mirror_requests_per_second: float = Field(default=10.0, ge=1.0, le=50.0)
    original_album_policy: Literal["earliest_album", "earliest_release", "prefer_user_edition"] = (
        "earliest_album"
    )
    featured_artist_policy: Literal["primary_only", "include_featured"] = "primary_only"
    featured_artist_join_style: Literal["feat.", "featuring", "ft."] = "feat."
    # 0.8.37 (part LA): a title or album research spells with
    # typographic marks (a U+2010 hyphen, curly apostrophes and quotes, an en or em dash, the
    # ellipsis character) is approved and written with the plain ASCII marks unless the file's
    # own value already uses that typographic mark ("plain", default), on every route (manual
    # approvals, Bulk Apply, Full Auto, tranches, automation); "research_marks" keeps the
    # behaviour before 0.8.37 (a manual approval writes research's marks; Full Auto's title check
    # keeps the file's title when only the marks differ). Artist names keep following the Plex
    # spelling (artist_name_canonical_source); a reviewer's own values are written as given.
    research_punctuation: Literal["plain", "research_marks"] = "plain"
    # ---- Album-choice rules: singles, VA originals, duets and soundtracks ----
    # Each default is the library policy; the other choices are its alternatives
    # (docs/album-choice-rules.md; application/release_policy.AlbumChoicePolicy). Research reads
    # every one but full_auto_single_only_automatic_last_year; a value other than its default
    # adds a segment to the Deep Research stamp, so unsettled research runs again after a change.
    # Singles: a single later collected on the act's album takes that album (later_album), or
    # keeps the single when the album came more than album_choice_much_later_album_years after
    # it (original_single).
    album_choice_single_later_album: Literal["later_album", "original_single"] = "later_album"
    # An album more than this many years after the song's single or soundtrack debut needs a
    # catalog's proof of its tracklist before Full Auto writes it (MUCH_LATER_ALBUM_YEARS).
    album_choice_much_later_album_years: int = Field(default=5, ge=1, le=30)
    # VA originals: a later artist album takes a song that debuted on a soundtrack or
    # compilation (first_artist_album), or the original stays (keep_va_original).
    album_choice_va_original_later_album: Literal["first_artist_album", "keep_va_original"] = (
        "first_artist_album"
    )
    # Rule (a): an album carrying the song only as a bonus track of some editions does not count
    # (not_counted), or stays first and is held for Review (review).
    album_choice_bonus_track_album: Literal["not_counted", "review"] = "not_counted"
    # Rule (a): an album group whose every edition carrying the recording came more than this
    # many years after the group's first release (a later or regional edition) does not count.
    album_choice_late_edition_years: int = Field(default=1, ge=0, le=10)
    # Rule (b): a duet takes the credited primary artist's first album (primary_artist), or the
    # earliest album of either singer (earliest_album).
    album_choice_duet_album: Literal["primary_artist", "earliest_album"] = "primary_artist"
    # Rule (c): a brand-new song first released on the act's own hits collection takes it
    # (hits_collection), or keeps its lead single (single).
    album_choice_hits_collection_debut: Literal["hits_collection", "single"] = "hits_collection"
    # 0.7.26: an MB-typed Album that is really the act's hits or singles collection is not the
    # song's album (not_artist_album), or it counts (artist_album).
    album_choice_hits_collection_album: Literal["not_artist_album", "artist_album"] = (
        "not_artist_album"
    )
    # A song first released on the act's single or EP titled for another song (a B-side), later
    # on a soundtrack, never on an album, takes that single (artist_single), or the soundtrack
    # (soundtrack).
    album_choice_b_side_before_soundtrack: Literal["artist_single", "soundtrack"] = "artist_single"
    # Rule (d): a lead single released before the soundtrack it promotes (even by days), never
    # on an album, takes the single (artist_single) or the soundtrack.
    album_choice_lead_single_before_soundtrack: Literal["artist_single", "soundtrack"] = (
        "artist_single"
    )
    # Rule (e): a soundtrack credited to the one artist who performs the song is that artist's
    # album (artist_album), or a soundtrack like any other (soundtrack).
    album_choice_artist_soundtrack: Literal["artist_album", "soundtrack"] = "artist_album"
    # Rule (f): a cast album or film musical credited to others (the composers) keeps album
    # artist Various Artists, or takes its own credit (release_credit).
    album_choice_composer_soundtrack_artist: Literal["various_artists", "release_credit"] = (
        "various_artists"
    )
    # Rule (g): an album of the act issued album_choice_archival_score_years or more after the
    # song's original soundtrack (an archival score) does not replace it, or counts.
    album_choice_archival_score: Literal["keep_original_soundtrack", "artist_album"] = (
        "keep_original_soundtrack"
    )
    album_choice_archival_score_years: int = Field(default=10, ge=1, le=60)
    # Rule (h): a soundtrack credited to several names, the song's artist among them, takes
    # Various Artists, or the joint credit (joint_credit).
    album_choice_several_name_soundtrack_artist: Literal["various_artists", "joint_credit"] = (
        "various_artists"
    )
    # Rule (i): a soundtrack credited to the artist on some releases and Various Artists on
    # others is that artist's album for the artist's songs, or Various Artists.
    album_choice_mixed_credit_soundtrack: Literal["lead_artist_album", "various_artists"] = (
        "lead_artist_album"
    )
    # An edit takes its song's (parent) album once the song is proven on it
    # (parent_album), or only an album carrying the edit's own recording (exact_version).
    album_choice_edit_album: Literal["parent_album", "exact_version"] = "parent_album"
    # 0.8.x (unreleased): a song whose fingerprint AcoustID matches strongly to an edit (a
    # video, radio or single edit) and whose parent album two catalogs agree on takes that album,
    # its length difference explained by the edit (parent_album, default: rulings on radio and
    # single edits); or it is held for Review as before (review).
    album_choice_fingerprint_edit: Literal["parent_album", "review"] = "parent_album"
    # Full Auto writes a song's single as its album (no album carries it) only for a single up
    # to this year (pre-LP singles); a later one stays in Review (_SINGLE_ONLY_AUTOMATIC_LAST_YEAR).
    full_auto_single_only_automatic_last_year: int = Field(default=1966, ge=1900, le=2100)
    # ---- Album-choice rules: hits collections, composers and EPs; release ranking ----
    # Each default is the library policy (docs/album-choice-rules.md). The album_choice_*
    # settings are research's (a value other than its default adds to the research stamp); the
    # full_auto_* ones and album_artist_featured_credit are read when Full Auto or Apply writes.
    # Rule (j): a new song released as a single shortly before the act's hits collection, never
    # on a regular album, takes the single (single), or the collection (hits_collection, the
    # answer of rule (c), album_choice_hits_collection_debut, for a song that debuts on one).
    album_choice_single_before_hits_collection: Literal["single", "hits_collection"] = "single"
    # Rule (k): a new recording first released on the act's hits, re-recordings or box-set
    # collection takes that collection (collection), the next regular album (next_album), or
    # waits for Review with both offered (review).
    album_choice_collection_new_recording: Literal["collection", "next_album", "review"] = (
        "collection"
    )
    # Rule (l): a film soundtrack credited to one composer or one music-director act takes that
    # credit as album artist (composer), or Various Artists (various_artists). Stage cast albums
    # and credits of several names stay Various Artists either way.
    album_choice_film_composer_soundtrack_artist: Literal["composer", "various_artists"] = (
        "composer"
    )
    # Rule (m): a label compilation MusicBrainz credits to one artist (Eminem Presents: The
    # Re-Up) is that artist's album for his own songs (artist_album), or Various Artists.
    album_choice_artist_credited_compilation: Literal["artist_album", "various_artists"] = (
        "artist_album"
    )
    # Rule (n): a single written as the album whose title equals one of the act's album titles
    # takes "<title> (single)" (single_suffix), or its exact title (exact_title).
    album_choice_single_title_clash: Literal["single_suffix", "exact_title"] = "single_suffix"
    # Rule (o): an EP counts as the later album of a single (ep_counts), or full albums only.
    album_choice_ep_later_album: Literal["ep_counts", "full_albums_only"] = "ep_counts"
    # A bonus or later edition, a hits collection, a later compilation, a remake, a reissue or
    # an undated release ranks below an original of the song that research also found
    # (below_original), or research's order stands (research_order).
    album_choice_flagged_release_rank: Literal["below_original", "research_order"] = (
        "below_original"
    )
    # Another act's recording of the song (a title-only, file-name or wrong-tag match the
    # fingerprint does not name) is offered only for Review, below the file's own act
    # (review_only), or ranked as research found it (as_ranked).
    album_choice_other_act_recording: Literal["review_only", "as_ranked"] = "review_only"
    # Full Auto never approves on its own a proposal without an album or a date, including the
    # values carried from a byte-identical twin (review); identity_fields writes its confident
    # title and artist.
    full_auto_proposal_without_release: Literal["review", "identity_fields"] = "review"
    # The values written to a byte-identical twin are carried only when today's rules accept
    # them (todays_rules: an album and a date, no compilation title, no Various Artists album
    # research did not prove, no research marker that holds the release), also when a reviewer
    # approved them for the twin; as_written follows a reviewer's twin as it stands.
    written_twin_checks: Literal["todays_rules", "as_written"] = "todays_rules"
    # A featured credit is never the album artist (primary_artist); as_credited writes the album
    # artist as research, a twin or the written artist credits it. A reviewer's own album-artist
    # value is written as it stands either way.
    album_artist_featured_credit: Literal["primary_artist", "as_credited"] = "primary_artist"
    # 0.7.91, rule (bn): the album artist is the act's plain name, the Plex name, without an
    # orchestra or accompaniment credit ("Neil Sedaka", not "Neil Sedaka with Stan Applebaum and
    # His Orchestra"), so the act's albums do not split in Plex (plain_name); as_credited writes
    # the release's credit. A reviewer's own value stands either way.
    album_artist_accompaniment_credit: Literal["plain_name", "as_credited"] = "plain_name"
    # An album artist that names a related act differently from the file's current album
    # artist, the act's Plex artist ("The Jimi Hendrix Experience" for "Jimi Hendrix"), would
    # split the act's tracks between two Plex artists: Full Auto leaves it for Review (review),
    # or writes it as planned (write).
    full_auto_album_artist_variant: Literal["review", "write"] = "review"
    # A proposal research marked as another act's or song's recording, or titled as another
    # performance (instrumental, karaoke, live, demo ...) than the file, is never approved by
    # Full Auto (review); write_confident_fields lets its routes write its confident fields.
    full_auto_identity_mismatch: Literal["review", "write_confident_fields"] = "review"
    # ---- Full Auto holds: fingerprint disagreement, header durations, placeholder titles ----
    # The catalog route (an album a catalog names, without MusicBrainz release proof) is not
    # taken for a proposal that is not a recording the file's fingerprint names (research's
    # "fingerprint disagrees" marker), unless research took its identity from an edit's own
    # recording (an edit takes its album): the album and date wait for Review and the track's
    # confident identity fields may still be written (review). allow: the catalog route is
    # taken despite the marker.
    full_auto_fingerprint_disagrees_release: Literal["review", "allow"] = "review"
    # A file whose header duration disagrees with its decoded audio (the header claims 5:33, the
    # audio runs 3:42) is held before its album and date are written (review): players and Plex
    # show the header's length, and which recording the file is needs a look. decoded:
    # research's decoded length decides.
    full_auto_unreliable_header_duration: Literal["review", "decoded"] = "review"
    # 0.7.92: a file whose decoded audio runs materially longer than its header's length (or
    # than its counted frames; a header of 4:19 over 17 minutes of audio, for example) is
    # damaged or several recordings joined. Research marks it duration_mismatch, Full Auto holds
    # the whole track for a listen and Review and the audio-integrity audit show it
    # (hold_for_listen); decoded_length: only the decoded length is compared
    # (full_auto_unreliable_header_duration still applies).
    duration_mismatch_hold: Literal["hold_for_listen", "decoded_length"] = "hold_for_listen"
    # A placeholder title ("Track01", "Track 10", "Untitled") names no song: a proposal matched on
    # one (a "Track01" matched to another act's "Track01") is left for Review unless the
    # fingerprint names the recording (review). allow: such a match is treated like any other.
    full_auto_placeholder_title: Literal["review", "allow"] = "review"
    # ---- The accuracy engine: earliest release, negative markers and version identity ----
    # Research's settings (a value other than its default adds to the research stamp;
    # docs/album-choice-rules.md). The earliest release that qualifies under the album-choice
    # rules across every recording of the file's own version (its fingerprint's recordings and
    # the search's matching recordings) leads (earliest_qualifying), or research's first
    # proposal (research_order).
    album_choice_earliest_release: Literal["earliest_qualifying", "research_order"] = (
        "earliest_qualifying"
    )
    # The recordings the earliest-release resolver may read from MusicBrainz beyond research's own,
    # per track (cached recordings cost nothing; 0 reads only the cache).
    album_choice_earliest_release_lookups: int = Field(default=4, ge=0, le=12)
    # A release the resolver moved up waits for Review (review), or Full Auto's usual proof gates
    # decide it (normal_gates).
    album_choice_earliest_release_lead: Literal["review", "normal_gates"] = "review"
    # A proposal carrying a release flag (postdating, much later, catalog-only, bonus, hits
    # collection, remake ...) never leads Review while the earliest clean release of the song is
    # known (earliest_clean); including_date_marks routes a proposal whose only mark is a
    # reduced or conflicting date too; flagged_only keeps only the flagged-release order
    # (album_choice_flagged_release_rank).
    album_choice_negative_marker_routing: Literal[
        "earliest_clean", "including_date_marks", "flagged_only"
    ] = "earliest_clean"
    # The recording the file's fingerprint and length name decides its version; a live, remix,
    # re-recorded or other-length version ranks below it (own_recording), or research's order
    # stands (research_order).
    album_choice_version_identity: Literal["own_recording", "research_order"] = "own_recording"
    # Two recordings of the song that the fingerprint does not both name count as one performance
    # when their lengths differ by at most this many seconds.
    album_choice_version_tolerance_seconds: int = Field(default=12, ge=1, le=60)
    # When the fingerprint and length name a recording the tags agree with while the file name
    # names another song or act, the fingerprint and tags decide, for Review (over_file_name),
    # or the file name vetoes them (file_name_vetoes).
    album_choice_fingerprint_identity: Literal["over_file_name", "file_name_vetoes"] = (
        "over_file_name"
    )
    # 0.7.90: a file whose tags a tagger identified automatically (it carries AcoustID or
    # MusicBrainz ids) while its file name and folders name another song, act or album: Deep
    # Research's proposals that only repeat those tags get a recording confidence of at most
    # 0.70 and the marker "embedded tagger identity conflicts with the file and folder names
    # v1", which holds them for Review (review); off: they keep their confidence. An automatic
    # tagger can name the wrong recording (a song tagged as a language lesson, for example), and
    # research would otherwise propose it with high confidence.
    research_embedded_identity_conflict: Literal["review", "off"] = "review"
    # ---- Hard tracks: more evidence for low-confidence proposals (0.8.37 part AC) ----
    # Deep Research's proposals below this confidence gather evidence from the sources below
    # (application/hard_track_evidence). Evidence never changes a proposal, its rank or its
    # score and never writes: it is added to the candidates for Review. Every source is off by
    # default.
    research_hard_track_threshold: Literal["below_80", "below_85", "below_90", "below_95"] = (
        "below_85"
    )
    # Which confidence Review shows, Full Auto acts on and the threshold compares: research's
    # score (score, default) or the evidence confidence (calibrated, 0.8.37 part AC2:
    # application/evidence_confidence, calibrated on reviewers' decisions): Full Auto writes a
    # field only when it is confident (0.95 or more from two independent kinds of evidence).
    research_confidence_routing: Literal["score", "calibrated"] = "score"
    research_confidence_threshold_percent: int = Field(default=95, ge=80, le=99)
    # The monthly accuracy report (application/accuracy_report): whether the automation server
    # makes it every month (monthly, default; read-only and cheap) or only on request (off), the
    # day of the month (1-28, so every month has it) and the local time it runs, the decision
    # window it measures, and when it suggests a refit of the
    # evidence confidence (never applied without a confirmation): when the confident band's whole
    # 95 % interval is below the target (interval_below, default), when its measured share is
    # (estimate_below), or never.
    accuracy_report_schedule: Literal["monthly", "off"] = "monthly"
    accuracy_report_day: int = Field(default=1, ge=1, le=28)
    accuracy_report_time: str = Field(default="04:00", pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    accuracy_report_window_days: int = Field(default=30, ge=7, le=365)
    accuracy_report_min_decisions: int = Field(default=30, ge=1, le=10000)
    confidence_refit_min_examples: int = Field(
        default=500, ge=CONFIDENCE_REFIT_MINIMUM_FLOOR, le=100000
    )
    accuracy_report_refit_rule: Literal["interval_below", "estimate_below", "never"] = (
        "interval_below"
    )
    # Apple's song search as identification evidence (apple): a same-length take's earliest
    # album; off by default. Text only leaves the computer (artist and title).
    # Deezer is not used for identification. 0.8.59 retired apple_deezer, which a
    # saved document or profile reads as apple (RETIRED_SETTING_VALUES).
    research_catalog_identity_evidence: Literal["off", "apple"] = "off"
    # When the proposal's album has no date or a later one,
    # Apple's first-edition year of the same album is suggested as its date, as Review evidence
    # only (review); off by default. A Discogs master year joins when Discogs search is on
    # (only for a proposal without a year).
    research_catalog_first_edition_date: Literal["off", "review"] = "off"
    # The folder's track lengths in track-number order compared with candidate releases'
    # tracklists from MusicBrainz (on): a TOC-like match names the release and the file's
    # position and title on it; off by default.
    research_album_sequence_evidence: Literal["off", "on"] = "off"
    research_exact_edition: Literal["off", "on"] = "off"
    # A show date in the file's or folder's names looks up the artist's recordings of that
    # show in the Internet Archive's Live Music Archive (on); off by default. Text only leaves
    # the computer (artist and date).
    research_live_music_archive: Literal["off", "on"] = "off"
    # The tags of the file's copy under genre_restore_mirror_roots (a backup copy of the
    # library), read only at the file's earliest known path (on); off by default.
    research_backup_tags: Literal["off", "on"] = "off"
    # Every recording the file's stored AcoustID matches name (no new AcoustID request),
    # looked up in MusicBrainz (the mirror when set): the earliest official album among them
    # is evidence (on); off by default.
    research_fingerprint_release_evidence: Literal["off", "on"] = "off"
    # The speech add-on's transcript of the file (content_speech_recognition local_whisper)
    # compared here with LRCLIB's lyrics of the candidates (lrclib); off by default. Only the
    # candidates' names and length leave the computer. Costs minutes of CPU per track.
    research_lyrics_evidence: Literal["off", "lrclib"] = "off"
    lyrics_lookup: Literal["off", "fill_empty"] = "off"
    lyrics_write_lrc: bool = False
    local_lyrics_enabled: bool = False
    # ---- Accuracy round 2 (0.8.37 part AC2) ----
    # Which of the recordings the file's audio fingerprint names Deep Research opens and gives to
    # the album-choice rules: every one that agrees with the file (all, default: the right album
    # was among them for 86 % of wrong proposals with matches) or the first three, as before
    # (first_three).
    research_fingerprint_leads: Literal["all", "first_three"] = "all"
    # A fingerprint match that agrees with the file's tags
    # (settled without Deep Research) is researched again once when the album-choice rules change
    # version (on_rules_change, default), or never (never, before 0.8.37).
    research_tag_match_rerun: Literal["on_rules_change", "never"] = "on_rules_change"
    # Limitation FA-9: a track whose research failed the same way twice waits until the app
    # version or the file changes (until_change, default), or is researched on every pass
    # (every_pass, before 0.8.37). A person can always ask for its research again.
    research_repeat_failure_backoff: Literal["until_change", "every_pass"] = "until_change"
    # ---- Album-choice rules: editions, soundtracks and collections ----
    # Each default is the library policy and the other choices are its alternatives
    # (docs/album-choice-rules.md). All are research's: a value other than its default adds to
    # the research stamp, so unsettled research runs again after a change.
    # Rule (p): a song whose only original release is an edition of an album (a bonus, deluxe,
    # special or later edition) or the act's own collection takes that edition, with its own
    # title and date (edition), or waits for Review with the album's first date (review).
    album_choice_edition_only_release: Literal["edition", "review"] = "edition"
    # Rule (q) (extends rule (d), album_choice_lead_single_before_soundtrack): the act's single
    # and the soundtrack carrying the song came out the same day: the single counts first
    # (artist_single), the soundtrack (soundtrack), or both wait for Review (review).
    album_choice_same_day_single_soundtrack: Literal["artist_single", "soundtrack", "review"] = (
        "artist_single"
    )
    # Rule (r): the act's album carrying the single's own recording more than
    # album_choice_much_later_album_years after the single keeps the single as the album
    # (keep_single), or takes the later album, held for Review unless a catalog proves it
    # (later_album).
    album_choice_single_much_later_album: Literal["keep_single", "later_album"] = "keep_single"
    # Rule (s): the recording of the file's singer was released by the band the singer belongs
    # to (MusicBrainz "member of band"): credit the band and take its release (band), take the
    # band's release under the singer's name (singer_name), or the band's releases do not count
    # (off). Review confirms either credit.
    album_choice_band_credit: Literal["band", "singer_name", "off"] = "band"
    # Rule (u) (beside rule (b), album_choice_duet_album): a duet whose credited primary artist
    # has no album carrying it takes the second artist's album with that artist as album artist
    # (second_artist_album), the duet's single (duet_single), or Review decides (review).
    album_choice_duet_without_primary_album: Literal[
        "second_artist_album", "duet_single", "review"
    ] = "second_artist_album"
    # Rule (v): a longer or unedited take of the song first released later on another release
    # takes that release (own_first_release), or the song's original album like an edit
    # (song_album).
    album_choice_longer_take: Literal["own_first_release", "song_album"] = "own_first_release"
    # Rule (w) (rule (k), album_choice_collection_new_recording, for remixes): a remix first
    # released on the act's hits collection takes that collection (collection), or the
    # collection is not proposed for a remix and the original song's album, as research ranks
    # it, is (original_album).
    album_choice_collection_remix: Literal["collection", "original_album"] = "collection"
    # Rule (x): a promotional release (MusicBrainz status Promotion, a Discogs "Promo" format)
    # never counts as the song's first release; the first commercial release does
    # (commercial_only), or any release counts (any_official).
    album_choice_promo_release: Literal["commercial_only", "any_official"] = "commercial_only"
    # Rule (y): a soundtrack credited to one singer and one composer, split between his songs
    # and the composer's score: the track's own act is album artist (singer_and_composer), or
    # Various Artists as for several names (various_artists, rule (h),
    # album_choice_several_name_soundtrack_artist).
    album_choice_split_soundtrack: Literal["singer_and_composer", "various_artists"] = (
        "singer_and_composer"
    )
    # Rule (z): an EP or budget LP that only repackages recordings released earlier is a
    # compilation, never the song's album (compilation); an EP with new recordings still counts
    # (rule (o), album_choice_ep_later_album). album: it counts as an album.
    album_choice_repackage_release: Literal["compilation", "album"] = "compilation"
    # ---- Album-choice rules: best-ofs, credits, titles, ensembles and date sources ----
    # Each default is the library policy and every other choice an alternative
    # (docs/album-choice-rules.md). The album_choice_* settings are research's (a value other
    # than its default adds to the research stamp); Full Auto reads
    # album_choice_name_tag_artist_conflict and album_choice_charity_ensemble too.
    # Rule (aa): a debut LP titled "The Best of ..." that MusicBrainz types as a compilation is
    # the act's album (artist_album), or a compilation like any other (compilation).
    album_choice_debut_best_of_album: Literal["artist_album", "compilation"] = "artist_album"
    # Rule (ab): the file name and the tags name different artists and no fingerprint decides:
    # the file's length compared with each artist's MusicBrainz recordings of the title decides
    # (evidence), the track waits for Review (review), or the tags decide (tags).
    album_choice_name_tag_artist_conflict: Literal["evidence", "review", "tags"] = "evidence"
    # Rule (ac): a duet's (or any multi-artist) credit in the release's order (release_credit),
    # or in the order the file's tags name the artists (tag_order).
    album_choice_duet_credit_order: Literal["release_credit", "tag_order"] = "release_credit"
    # Rule (ad): tracks already written under another region's title of the same album keep it
    # (keep_written), or are rewritten to the title research chooses (rewrite_original).
    album_choice_regional_title: Literal["keep_written", "rewrite_original"] = "keep_written"
    # Rule (ae): an album reissued under another title takes the title it is generally known and
    # issued under, the title most of its editions carry (best_known_title), the original
    # edition's title always (original_title), or MusicBrainz's release-group title
    # (group_title).
    album_choice_retitled_reissue: Literal["best_known_title", "original_title", "group_title"] = (
        "best_known_title"
    )
    # Rule (ag): a charity ensemble's recording (USA for Africa "We Are the World", Band Aid "Do
    # They Know It's Christmas?") keeps album artist Various Artists (various_artists), or takes
    # the ensemble's name (ensemble). Names beyond the built-in list (comma-separated).
    album_choice_charity_ensemble: Literal["various_artists", "ensemble"] = "various_artists"
    album_choice_charity_ensemble_names: str = ""
    # Rule (ah) (extends rule (i), album_choice_mixed_credit_soundtrack): a soundtrack
    # MusicBrainz credits only to Various Artists is its lead act's album for that act's songs
    # (lead_act_album), or Various Artists for every song (various_artists). One cached
    # MusicBrainz release lookup reads its credits.
    album_choice_va_soundtrack_lead_act: Literal["lead_act_album", "various_artists"] = (
        "lead_act_album"
    )
    # Rule (ai) (extends rule (u), album_choice_duet_without_primary_album): a multi-artist
    # credit whose earlier names have no album carrying the song takes the next credited
    # artist's album, in credit order (any_credited_artist), or only the second artist's
    # (second_artist_only, rule (u)).
    album_choice_duet_credited_artist_album: Literal[
        "any_credited_artist", "second_artist_only"
    ] = "any_credited_artist"
    # Rule (aj) (the VA-originals rule): the act's album edition that added the song after its
    # soundtrack or compilation debut is the song's first artist album (album_edition), or only
    # an album's original editions count (original_editions_only, the late-edition rule of rule
    # (a), album_choice_late_edition_years).
    album_choice_va_original_album_edition: Literal["album_edition", "original_editions_only"] = (
        "album_edition"
    )
    # Rule (ak): when release dates disagree, the first source of this order that dates the
    # album wins: musicbrainz (its own date), catalog_consensus (two or more catalogs agreeing on
    # a nearby year), discogs, wikidata (Wikipedia's data), apple, deezer; a disagreement no
    # listed source settles waits for Review. The order "catalog_consensus" alone lets only the
    # catalogs' agreement settle a date.
    album_choice_date_source_order: str = ", ".join(DEFAULT_DATE_SOURCE_ORDER)
    # Rule (al) (beside rules (d) and (q)): the act's single and a soundtrack that cannot be
    # ordered by the day (one or both dated to the month only): the soundtrack (soundtrack), or
    # both wait for Review (review).
    album_choice_unordered_single_soundtrack: Literal["soundtrack", "review"] = "soundtrack"
    # Rule (am) (beside rule (f), album_choice_composer_soundtrack_artist): a concept album or
    # rock opera credited to its writers (Chess, Jesus Christ Superstar 1970) is the song's
    # original with album artist Various Artists like a cast album (various_artists), with the
    # album's own credit (release_credit), or another act's album that does not count
    # (not_counted).
    album_choice_concept_album: Literal["various_artists", "release_credit", "not_counted"] = (
        "various_artists"
    )
    # Album-choice rules: same-day duets, solo singles, precise dates and library twins.
    # Rule (ao): a duet released the same day on both singers' albums with reversed credits takes
    # the album of the artist the single credits first, that artist primary (single_credit:
    # "When You Believe" on Mariah Carey's "#1's"), the recording's own first credited artist
    # (recording_credit), or both albums for Review (review).
    album_choice_same_day_duet_albums: Literal["single_credit", "recording_credit", "review"] = (
        "single_credit"
    )
    # Rule (ap): a solo single tagged as the soloist's band is credited to the soloist (soloist:
    # Greg Lake's "I Believe in Father Christmas", not Emerson, Lake & Palmer), or the band in the
    # tags stays the file's act (band_tag).
    album_choice_solo_single_band_tag: Literal["soloist", "band_tag"] = "soloist"
    # Rule (at) (refines rule (ak), album_choice_date_source_order): when the first source dates
    # the album only to the year (or month) and another source gives a fuller date of that year
    # no source contradicts, the fuller date is written (keep_precise: "September", 1978-11-18),
    # or the first source's precision (first_source_precision).
    album_choice_uncontradicted_precise_date: Literal["keep_precise", "first_source_precision"] = (
        "keep_precise"
    )
    # Rule (av): an acoustic-fingerprint match with a library copy whose metadata was approved is
    # identity evidence for a file whose name and tags name different acts (accept), or not
    # (ignore).
    album_choice_library_fingerprint_identity: Literal["accept", "ignore"] = "accept"
    # Rule (aw): a regional album title is retitled to its library twin's written title
    # ("Breakdance" to "Breakin'") only when other evidence confirms the same song: the same
    # MusicBrainz recording or a matching acoustic fingerprint (confirmed_only); also when only
    # the names agree and the twin's title is another edition's of the album (twin_title); or
    # never (never).
    album_choice_regional_twin_title: Literal["confirmed_only", "twin_title", "never"] = (
        "confirmed_only"
    )
    # ---- Album-choice rules: unordered releases, editions, file names and credited names ----
    # Each default is the library policy and every other choice an alternative
    # (docs/album-choice-rules.md). The album_choice_* settings are research's (a value other
    # than its default adds to the research stamp); Full Auto holds their moderate markers.
    # Rule (az) (refines rules (c) and (j)): the act's single and the hits collection that
    # introduced a new song, in the same year and not orderable by date: the single (single:
    # Kenny Rogers "Lady", 1980), the collection (hits_collection, as rule (c),
    # album_choice_hits_collection_debut, decides), or Review (review).
    album_choice_unordered_single_hits_collection: Literal[
        "single", "hits_collection", "review"
    ] = "single"
    # Rule (ba) (refines rule (p), album_choice_edition_only_release): a song added only on a
    # later main edition of an album (the same title, no deluxe or bonus edition) takes the
    # original album's title and date (original_album_date: *NSYNC, 1997-05-30, for the 1998 US
    # edition's song), or that edition's (edition_date).
    album_choice_later_main_edition_date: Literal["original_album_date", "edition_date"] = (
        "original_album_date"
    )
    # Rule (bb): a file name machine-renamed from an outside fingerprint match to another song,
    # while the tags and the folder name the hit: the tags and the folder decide, for Review
    # (tags_and_folder), or the file name does (file_name). An approved library copy whose
    # fingerprint matches the file and whose title agrees with the file name keeps the file name.
    album_choice_machine_renamed_file_name: Literal["tags_and_folder", "file_name"] = (
        "tags_and_folder"
    )
    # Rule (bc): "instrumental", "a cappella" or "acapella" in the file name while the tags name
    # the vocal song and the lengths agree: hold for a listen (hold_for_listen), or the tags
    # decide (tags).
    album_choice_instrumental_file_name: Literal["hold_for_listen", "tags"] = "hold_for_listen"
    # Rule (bd): a recording the release credits under another name than the performer's own:
    # the credited name ("All American Boy": Bill Parsons, credited_name), or the performer's own
    # name (Bobby Bare, performer).
    album_choice_credited_name: Literal["credited_name", "performer"] = "credited_name"
    # Rule (be) (beside rule (m), album_choice_artist_credited_compilation): a label showcase
    # album credited to a group name ("Nas & Ill Will Records Presents QB's Finest") counts as
    # that group's album (group_album), or is a Various Artists compilation (various_artists).
    album_choice_showcase_group_album: Literal["group_album", "various_artists"] = "group_album"
    # Rule (bg): the act's albums of two countries in the same year (the UK "Herman's Hermits"
    # and the US "Introducing Herman's Hermits"): the act's original country's (original_country),
    # the date order (earliest_date), or Review (review).
    album_choice_debut_edition_country: Literal["original_country", "earliest_date", "review"] = (
        "original_country"
    )
    # Rule (bh): a re-release single that introduced a new mix takes its own date (own_date:
    # "Magic Carpet Ride", the 1997 re-release), or the original single's (original_date).
    album_choice_new_mix_rerelease: Literal["own_date", "original_date"] = "own_date"
    # Rule (bi): an approved library copy on a Various Artists compilation is no proof of the
    # song's original: research moves the track to the artist's original and the copy is flagged
    # for reopening (research_artist_original), or the copy's compilation is followed
    # (keep_with_copy).
    album_choice_va_library_copy_evidence: Literal["research_artist_original", "keep_with_copy"] = (
        "research_artist_original"
    )
    # Rule (bj) (rule (al), album_choice_unordered_single_soundtrack, does not extend to it):
    # the act's single and a multi-artist compilation that cannot be ordered by the day: the
    # single (single: "Santa Baby"), the compilation (compilation, as rule (al) decides a
    # soundtrack), or Review (review).
    album_choice_unordered_single_compilation: Literal["single", "compilation", "review"] = "single"
    # Rule (bk) (extends rule (aa), album_choice_debut_best_of_album): the act's debut LP that
    # collects its earlier singles (MusicBrainz types it Compilation: Kitty Wells' Country Hit
    # Parade, 1956) is its album (artist_album), or a collection that never counts (collection).
    album_choice_debut_singles_collection: Literal["artist_album", "collection"] = "artist_album"
    # Rule (bl): the act's album released before its single ("Night Train": the 1961 LP, the 1962
    # single) is the song's album (album), the single (single), or Review (review).
    album_choice_album_before_single: Literal["album", "single", "review"] = "album"
    # Rule (bm): when MusicBrainz lists only a later CD reissue of an LP, the original LP year is
    # kept (original_lp_year: Christmas With Marty Robbins, 1967), or the catalog's date is written
    # (catalog_date).
    album_choice_reissue_only_catalog_date: Literal["original_lp_year", "catalog_date"] = (
        "original_lp_year"
    )
    # 0.7.91 (with rule (av), album_choice_library_fingerprint_identity): Deep Research
    # compares a file whose identity or version is unresolved with the approved library copies'
    # stored fingerprints (Chromaprint, bit error rate at most 0.15): a match whose identity and
    # album research corroborates settles it (settle), is only reported (report), or nothing is
    # compared (off). Settling needs album_choice_library_fingerprint_identity=accept.
    album_choice_library_fingerprint_holds: Literal["settle", "report", "off"] = "settle"
    # 0.7.91: when the decided release is the original, the track and disc position come from
    # the original edition's tracklist (original_edition: Ladies' Night 1/6, not the 2013
    # reissue's 10/12), or from the proposed release (proposed_release).
    album_choice_track_position_edition: Literal["original_edition", "proposed_release"] = (
        "original_edition"
    )
    # 0.7.91: a proposal's album title is its release's own title, a trailing edition qualifier
    # removed; the release group's title only when the release has none (release_title), or the
    # release group's title (release_group_title, which gives "Phil Seymour 1" for the LP "Phil
    # Seymour" and "R" for "Rated R"). Research and Identification alike.
    album_title_source: Literal["release_title", "release_group_title"] = "release_title"
    # 0.7.91: when the file's tag year or a chart folder's year dates the original, the original
    # recording ranks ahead of research's later acoustic, a cappella, re-recorded or live take
    # and of a later reissue of the same album (original_first), or research's order stands
    # (research_order).
    album_choice_tag_year_original: Literal["original_first", "research_order"] = "original_first"
    # ---- Album-choice rules: title songs, studio casts, edits and long versions ----
    # Rule (bo): a pop title song by another performer on a film soundtrack credited to the
    # score's composer (the James Bond title songs: Shirley Bassey's "Goldfinger" on John Barry's
    # soundtrack) takes album artist Various Artists (various_artists), or the composer as rule
    # (l), album_choice_film_composer_soundtrack_artist, gives every song of such a soundtrack
    # (composer).
    album_choice_title_song_soundtrack: Literal["various_artists", "composer"] = "various_artists"
    # Rule (bp): the act's single released shortly before a soundtrack that carried only edits of
    # the song is the full version's album (single: Melanie B "Word Up"), or a month tie gives the
    # soundtrack (soundtrack, rule (al)).
    album_choice_soundtrack_edit_single: Literal["single", "soundtrack"] = "single"
    # Rule (bq): a studio-cast album (South Pacific's studio cast: "Bali Ha'i") takes album artist
    # Various Artists (various_artists), or its own credit (release_credit).
    album_choice_studio_cast_album: Literal["various_artists", "release_credit"] = "various_artists"
    # Rule (br): a soundtrack edit whose full take was first released as a B-side takes that
    # single, its parent (b_side_single: Roxy Music "Lover"), or the soundtrack its own recording
    # first appeared on (soundtrack).
    album_choice_edit_b_side_parent: Literal["b_side_single", "soundtrack"] = "b_side_single"
    # Rule (bs): a long version takes the compilation it first appeared on, or the single when it
    # was released as one (first_release: Der Kommissar's long version), or research's order
    # stands (research_order).
    album_choice_long_version: Literal["first_release", "research_order"] = "first_release"
    # Rule (bt): a classical excerpt whose album stands only because an approved copy sits on a
    # Various Artists set is held until its original recording is matched (hold_until_original:
    # the Hallelujah Chorus), or keeps the copy's album (keep_with_copy).
    album_choice_classical_va_copy: Literal["hold_until_original", "keep_with_copy"] = (
        "hold_until_original"
    )
    # ---- Album-choice rules: soundtrack mixes, themes, split singles and bonus discs ----
    # Rule (bu): a soundtrack mix whose fingerprint is close to, but does not match, the album
    # version (Chromaprint bit error about 0.15-0.30, a similar length) takes the album the version
    # is closest to (closest_album: Guns N' Roses "Knockin' on Heaven's Door", the Days of Thunder
    # copy, goes to Use Your Illusion II), its own release (own_release: the soundtrack it sits
    # on), or both wait for Review (review).
    album_choice_near_match_mix: Literal["closest_album", "own_release", "review"] = "closest_album"
    # Rule (bv): a themed album collecting the act's earlier themes counts as the act's album,
    # so a single goes to the later album (album: Frankie Laine "Rawhide", the 1958 single, goes
    # to Hell Bent for Leather, 1961), or it is a compilation and the single stays (compilation).
    album_choice_themes_collection: Literal["album", "compilation"] = "album"
    # Rule (bw): a single split between two acts (the A-side by one act, the B-side by another)
    # takes each track's own act as album artist (track_act: Victor Young's "Around the World" on
    # the 1957 Decca single keeps Victor Young), the A-side's act for both sides (a_side_act), or
    # Various Artists (various_artists).
    album_artist_split_single: Literal["track_act", "a_side_act", "various_artists"] = "track_act"
    # Rule (bx): rule (p), album_choice_edition_only_release (an act's own hits collection is
    # the album when it is the only release), covers a hits collection's bonus disc: a take
    # released only on a bonus disc takes that edition, disc number included
    # (bonus_disc_edition: Crowded House's live "Don't Dream It's Over" goes to Recurring Dream,
    # the UK edition, disc 2), research's order stands (research_order), or both wait for Review
    # (review).
    album_choice_hits_bonus_disc: Literal["bonus_disc_edition", "research_order", "review"] = (
        "bonus_disc_edition"
    )
    # Rule (by): a soundtrack original stays on the soundtrack while a later acoustic or live
    # re-recording goes to its own acoustic or live album, told apart by the fingerprint and the
    # length and held when they cannot be (by_recording: Black Lab "Keep Myself Awake", the Buffy
    # soundtrack for the original and Unplugged, 2011, for the re-recording), the soundtrack for
    # both (soundtrack), or both wait for Review (review).
    album_choice_soundtrack_rerecording: Literal["by_recording", "soundtrack", "review"] = (
        "by_recording"
    )
    # ---- Album-choice rules: demos, score cues, BBC sessions, remixes and editions ----
    # Rule (bz): an act's own demo album (MusicBrainz secondary type Demo, or a "Demos" title)
    # counts as its album unless a later regular album of the act carries the same songs
    # (album_unless_replaced: Full Blown Rose "Demos 2004" counts; a demo album a debut LP
    # re-recorded does not), always counts (always_album), or never counts (not_album).
    album_choice_demo_album: Literal["album_unless_replaced", "always_album", "not_album"] = (
        "album_unless_replaced"
    )
    # Rule (ca): a score cue first released on a Various Artists song soundtrack and later on the
    # composer's own score album keeps the VA soundtrack (va_soundtrack), or takes the score
    # album as the composer's later artist album (score_album).
    album_choice_score_cue_soundtrack: Literal["va_soundtrack", "score_album"] = "va_soundtrack"
    # Rule (cb): an archival BBC recording first released on a Various Artists soundtrack takes
    # the act's own BBC Sessions album when it came out within a year of the soundtrack
    # (bbc_album_within_year), else the soundtrack; soundtrack keeps the soundtrack always;
    # bbc_album takes the BBC album however late.
    album_choice_bbc_session_soundtrack: Literal[
        "bbc_album_within_year", "soundtrack", "bbc_album"
    ] = "bbc_album_within_year"
    # Rule (cc): a remix first released on the act's single takes the act's later remix album as
    # "the later album" (later_album), or keeps the single (single: a remix album counts as a
    # compilation).
    album_choice_remix_album: Literal["later_album", "single"] = "later_album"
    # Rule (cd): a single's radio edit of a track the act's own collection added only in a later
    # edition takes the collection (collection: Baz Luhrmann "Everybody's Free (To Wear
    # Sunscreen)"), or keeps the single (single).
    album_choice_radio_edit_collection: Literal["collection", "single"] = "collection"
    # Rule (ce): a song first released on a Various Artists original whose later artist album
    # carries it only on a foreign (another country's) edition takes that edition
    # (foreign_edition: Jet "Hey Kids", the US edition of Shine On), or keeps the VA original as a
    # bonus-only album does (keep_va_original; rule (a), album_choice_bonus_track_album).
    album_choice_foreign_edition_album: Literal["foreign_edition", "keep_va_original"] = (
        "foreign_edition"
    )
    # Rule (cf): a B-side first sold on a special edition's bonus disc and later on the act's
    # B-sides collection takes the special edition (special_edition: Moby "Whispering Wind"), or
    # the B-sides collection (b_sides_collection).
    album_choice_bonus_disc_b_side: Literal["special_edition", "b_sides_collection"] = (
        "special_edition"
    )
    # ---- Album-choice rules: editions that carry another recording, radio edits, joint
    # albums, album credits and compilation frames ----
    # Rule (ch): when the edition another rule names (the foreign edition of rule (ce), the
    # special edition of rule (cf), the bonus disc of rule (bx), the edition of rule (p))
    # carries another recording than the file, the file's recording's own first release wins,
    # the recording rule (v), album_choice_longer_take, beating the edition rule
    # (recording_first_release: Jet "Hey Kids", the 2003 original on the B-side of the UK "Are
    # You Gonna Be My Girl" single, not Shine On's US edition with the 2006 re-recording); or the
    # named edition is taken whatever recording it carries (ruled_edition).
    album_choice_edition_recording: Literal["recording_first_release", "ruled_edition"] = (
        "recording_first_release"
    )
    # Rule (cm): a radio edit is a recording of its own under rule (ch): it keeps its own first
    # release, and the collection of rule (cd), album_choice_radio_edit_collection, takes it only
    # when the collection's edition carries that same edit (fingerprint or length)
    # (edit_first_release); or rule (cd) takes the collection whatever take it carries
    # (collection_any_take).
    album_choice_radio_edit_recording: Literal["edit_first_release", "collection_any_take"] = (
        "edit_first_release"
    )
    # Rule (cj): the album artist of a joint album (a release MusicBrainz credits to two or more
    # artists, "Diana Ross & The Supremes and The Temptations") is the joint credit, never
    # trimmed to one act, cut at "with" or treated as an accompaniment by rule (bn),
    # album_artist_accompaniment_credit (joint_credit); or the track's own act, which is usually
    # the first act (track_act).
    album_artist_joint_album: Literal["joint_credit", "track_act"] = "joint_credit"
    # 0.7.96: a compilation rip of an act's own album can carry "Various Artists" as its album
    # artist. A candidate approval whose release is the act's own album, EP or single
    # (MusicBrainz types, credited to the act) writes the release's credit as album artist
    # instead of a raw "Various Artists" (release_credit), or keeps the file's album artist
    # (keep_current).
    album_artist_various_on_artist_album: Literal["release_credit", "keep_current"] = (
        "release_credit"
    )
    # Rule (cl): when an album is written, the original-date frames (ID3 TDOR/TORY/originalyear,
    # MP4 and Vorbis equivalents) take the album date and the compilation flag and a "Various
    # Artists" album-artist sort are cleared, except on a Various Artists original, so Plex does
    # not split the album over stale frames of a compilation rip (align); their earlier values
    # are kept in the write's receipt and journal before-state, and the recovery backup restores
    # every byte on Undo. Or such frames are preserved byte for byte (preserve).
    album_write_original_frames: Literal["align", "preserve"] = "align"
    # ---- Album-choice rules: length and fingerprint identity, long versions, debuts,
    # reissues, outtakes, titles and dates ----
    # Rule (cv) (refines rule (bb), album_choice_machine_renamed_file_name): when the file's
    # length AND its fingerprint match a recording of a song, that song wins over the tags, the
    # folder and the file name (length_and_fingerprint: the stronger evidence); or the tags and
    # folder of rule (bb) decide a machine-renamed file name (tags_and_folder).
    album_choice_length_fingerprint_identity: Literal[
        "length_and_fingerprint", "tags_and_folder"
    ] = "length_and_fingerprint"
    # Rule (cw) (refines rule (bs), album_choice_long_version): a long version released the same
    # year on the act's LP and on a 12-inch single whose label says it is "from the LP" takes the
    # LP (lp, default), or the 12-inch single (twelve_inch).
    album_choice_long_version_lp: Literal["lp", "twelve_inch"] = "lp"
    # Rule (cx) (extends rule (bu), album_choice_near_match_mix): the album version a soundtrack
    # mix is closest to counts even when the album titles its version a remix (closest_album:
    # Fuel "Won't Back Down", the Daredevil copy, goes to Natural Selection), or a remix-titled
    # album version is passed over (not_remix).
    album_choice_near_match_remix_title: Literal["closest_album", "not_remix"] = "closest_album"
    # Rule (da): an act's independent debut album later replaced by a major-label album with the
    # same recordings counts as the original album (original_album: Vanilla Ice "Ice Ice Baby" on
    # Hooked, 1989, not To the Extreme, 1990; Ludacris on Incognegro), or the major-label album
    # does (major_label_album).
    album_choice_independent_debut: Literal["original_album", "major_label_album"] = (
        "original_album"
    )
    # Rule (db) (beside rules (a), (ba) and (aj)): a song first released on a Various Artists
    # soundtrack that the act's album added only on a reissue a year or more after the album's
    # first edition keeps the soundtrack (soundtrack: Boyz II Men "End of the Road", Boomerang
    # 1992, not the 1993 reissue of Cooleyhighharmony), or takes the reissued album dated as the
    # original album (reissue_album). An edition of the album's own first year stays with rule
    # (aj), album_choice_va_original_album_edition.
    album_choice_reissue_soundtrack_song: Literal["soundtrack", "reissue_album"] = "soundtrack"
    # Rule (dc) (refines rule (p) with rule (ba)): an outtake first released on an album's
    # remaster or deluxe edition takes that edition with the original album's date
    # (original_album_date: Robin Trower "Day of the Eagle (outtake 2)" on the 2007 Bridge of
    # Sighs remaster, dated 1974), or the edition's own date (edition_date, as rule (p) alone
    # decides).
    album_choice_remaster_outtake_date: Literal["original_album_date", "edition_date"] = (
        "original_album_date"
    )
    # Rule (de) (refines album_title_source = release_title): the album title is the one printed
    # on the decided original edition, look-alike characters normalized; a stylization in another
    # script takes the readable release-group title (Ministry "Psalm 69" for "ΚΕΦΑΛΗΞΘ") and a
    # regional retitle follows the original country's edition (T'Pau "Bridge of Spies", not the
    # US "T'Pau") (printed_original_edition, default); or the chosen release's own title
    # (chosen_release).
    album_title_original_edition: Literal["printed_original_edition", "chosen_release"] = (
        "printed_original_edition"
    )
    # Rule (df) (refines rule (ak), album_choice_date_source_order): MusicBrainz's date wins only
    # when it looks right; a promotional or placeholder date (a no-country or worldwide
    # YYYY-01-01) or a lone outlier (one release a season or more before every other official
    # edition, contradicted by another source) gives way to the best reasonable date of the other
    # evidence (best_reasonable: Kelly Clarkson's Breakaway, 2004-11-30, not MusicBrainz's 2003),
    # or MusicBrainz's earliest date always wins (musicbrainz, as rule (ak) alone decides).
    album_choice_implausible_musicbrainz_date: Literal["best_reasonable", "musicbrainz"] = (
        "best_reasonable"
    )
    # Rule (dg) (beside rules (d), (q), (al) and (l)): the act's single released the same month
    # as a soundtrack credited to its composer (the day cannot order them) takes the single
    # (single: Blondie "Call Me", 1980-02, not Giorgio Moroder's American Gigolo), the soundtrack
    # (soundtrack, rule (al)), or both wait for Review (review).
    album_choice_same_month_composer_soundtrack: Literal["single", "soundtrack", "review"] = (
        "single"
    )
    # ---- Fingerprint twins, album credits, identity checks and research completion ----
    # Many reviewer overrides copy an earlier decision or an approved twin. A file whose
    # fingerprint matches approved or written copies whose decision passes the contradictions
    # audit's authority rules gets a proposal of that decision, which leads when it agrees with
    # research (lead_when_consistent), is only offered for Review (offer_only), or is not made
    # (off).
    album_choice_twin_decision_lead: Literal["lead_when_consistent", "offer_only", "off"] = (
        "lead_when_consistent"
    )
    # Extends rule (at), album_choice_uncontradicted_precise_date: a precise release date of a
    # fingerprint twin's decision of the same release fills a year-only date (fill_year_only), or
    # the year stays (off).
    album_choice_twin_precise_date: Literal["fill_year_only", "off"] = "fill_year_only"
    # The album artist of an artist album is the release's own artist credit, the track's joint
    # credit staying the track artist (release_credit: "Under Pressure" keeps the track artist
    # Queen & David Bowie, Hot Space the album artist Queen), or the track's credit
    # (track_credit).
    album_artist_joint_track_credit: Literal["release_credit", "track_credit"] = "release_credit"
    # When the song's original editions number it differently (Glitter, In Search Of...), no
    # track number is written (omit), or the first edition's number is (first_edition).
    album_choice_track_position_ambiguous: Literal["omit", "first_edition"] = "omit"
    # A file can carry another act's tags. When the file's AcoustID top match (score 0.90 or
    # more) names another act and another title than the tags, research marks
    # identity_conflict_fingerprint and Full Auto holds the track for a listen
    # (hold_for_listen); fingerprint_identity researches the fingerprint's identity first and
    # offers the tags' second without a hold; tags follows the tags.
    identity_fingerprint_conflict: Literal["hold_for_listen", "fingerprint_identity", "tags"] = (
        "hold_for_listen"
    )
    # How far apart two copies' fingerprints are aligned for the twin and hold checks: a coarse
    # pass over this many seconds either way, then the fine alignment around the best offset
    # (default 60 s).
    fingerprint_alignment_max_seconds: int = Field(default=60, ge=10, le=90)
    # Rows can end without a candidate for a transient reason. At the end of a Deep Research
    # call its rows left deferred (provider unavailable, budget timeout, network failure, stale
    # fingerprint) are researched once more after the provider recovers (retry_once), or left
    # for a later pass (off).
    deep_research_complete_deferred: Literal["retry_once", "off"] = "retry_once"
    # How long the completion pass waits for the shared circuit breaker to close (seconds).
    deep_research_completion_wait_seconds: int = Field(default=600, ge=0, le=1800)
    # How long one track's research waits out provider outages before it defers (seconds;
    # default 180).
    deep_research_outage_wait_seconds: int = Field(default=180, ge=0, le=1800)
    # An HTTP 503 from musicbrainz.org halves the MusicBrainz request rate for 60 s, then the
    # rate climbs back, before a failure counts toward the shared breaker (slow_down), or every
    # 503 counts toward the breaker at once (breaker).
    musicbrainz_503_backoff: Literal["slow_down", "breaker"] = "slow_down"
    # Consecutive retryable failures of a provider that open its shared circuit breaker
    # (default 2).
    breaker_failure_threshold: int = Field(default=2, ge=1, le=10)
    # The longest cooldown of a provider's shared circuit breaker (seconds; default 300).
    breaker_max_cooldown_seconds: int = Field(default=300, ge=60, le=1800)
    # The approved_contradictions audit: the raw Library majority can be wrong (The Go-Go's
    # written "Go-Go's"), so artist and album-artist spellings follow the artist-name
    # authority, the preferred spellings (artist_name_preferred_spellings), then the plain name
    # of rule (bn), album_artist_accompaniment_credit, and album titles the release's own title
    # (authority), or the Library's majority (library_majority).
    approved_contradictions_spelling: Literal["authority", "library_majority"] = "authority"
    # The same audit: a Various Artists copy decides other copies only as a proven original
    # (research's VA-original mark, or dated no later than every dated copy on the act's own
    # album or single, at least one: proven_original), or whenever no artist copy is dated
    # before it, also without any (dated_original).
    approved_contradictions_va_authority: Literal["proven_original", "dated_original"] = (
        "proven_original"
    )
    # The spelling splits audit: the release's own title first (an album already in it is kept,
    # so Plex's spelling is not proposed over the release's colon form), at most one spelling
    # per album, artists by the name authority order (release_title), or Plex's spelling of each
    # field (plex_spelling).
    spelling_splits_authority: Literal["release_title", "plex_spelling"] = "release_title"
    # Artwork discovery: a Discogs album master credited to Various Artists that carries the
    # album's title and was first released in the album's year is offered as the album's own
    # cover, the album then also searched on Discogs as free text (same_year), or it is another
    # act's album and not offered (another_act). Example: Baz Luhrmann's "Something for
    # Everybody" is Discogs master 278046, "Various - Bazmark Inq. Presents Something For
    # Everybody".
    artwork_discogs_various_artists_master: Literal["same_year", "another_act"] = "same_year"
    # 0.7.46: the canonical spelling of an artist is the title of its
    # Plex agent-matched artist ("plex"), else MusicBrainz's name; "musicbrainz" reverses them.
    artist_name_canonical_source: Literal["plex", "musicbrainz"] = "plex"
    # 0.7.90, rule (af): the band's preferred spelling wins over every other source ("98°", not
    # "98 Degrees"): "variant = preferred" pairs separated by semicolons; the artist-name
    # authority uses the preferred spelling for every spelling of the variant, and
    # Library > Artist Names (library.artists.unify) writes it library-wide.
    artist_name_preferred_spellings: str = "98 Degrees = 98°"
    # 0.7.95, rule (cg): an act a release credits by a shorter billing name than its Plex artist
    # ("Nilsson" on Nilsson Schmilsson; Plex: "Harry Nilsson") is written in the release's own
    # billing, as the preferred spelling 98° is (release_credit), so the Plex name applies only
    # where the release credit does not name the act in another billing form; the spelling
    # audits and the Plex check then keep the billing and flag no spelling split. Or the Plex
    # artist's name (plex_name).
    artist_name_release_billing: Literal["release_credit", "plex_name"] = "release_credit"
    # 0.7.90: the spelling an approved credit (artist and album artist) is written in.
    # library (default): the artist-name authority's canonical spelling, else the spelling the
    # Library already uses for that act (the same spelling key: case, "The", "&"/"and",
    # typographic marks; a nickname in quotes; the diacritics a provider dropped; a MusicBrainz
    # alias), so a candidate's "Tony Toni Tone" or "Miracles" does not become a second Plex
    # artist beside "Tony! Toni! Toné!" and "The Miracles". as_researched: the candidate's own
    # spelling unless the authority recorded one.
    approved_credit_spelling: Literal["library", "as_researched"] = "library"
    fill_missing_sort_names: bool = False
    fill_missing_song_artists: bool = False
    # 0.9.9: only with the option above. An MP3 or MP2 whose tag is ID3v2.3 (or absent) changes
    # to ID3v2.4 when its separate artists are added. Never for a song without a new list.
    song_artists_id3v24: bool = False
    # 0.9.8: artist names in your own alphabet. On: an artist or album artist written in an
    # alphabet outside artist_names_alphabet_scripts is written as the artist's primary
    # MusicBrainz alias for the first language of artist_names_alphabet_languages that has one
    # ("Тихий Лис" -> "Tikhiy Lis"); without such an alias the name stays. Library > Artist
    # names converts existing songs, approvals write new ones, and Full Auto converts only artist
    # values it writes anyway. Song titles, albums, other credits and sort names never change. Off
    # (default): names stay in their own alphabet.
    artist_names_alphabet: bool = False
    # MusicBrainz locales in order of preference: "en", "en_GB, en", "de".
    artist_names_alphabet_languages: str = Field(default="en", max_length=200)
    # The alphabets you read: a name written only in these never changes ("Latin, Cyrillic").
    artist_names_alphabet_scripts: str = Field(default="Latin", max_length=300)
    # 0.7.91: the album title and album artist an approval writes converge to the spelling the
    # Library's other copies of the same album already use (the same release group or album key;
    # the majority), so spellings such as "Joan Jett" / "Joan Jett & The Blackhearts", a ratio
    # colon (U+2236) or a curly apostrophe do not split the album in Plex (library_majority);
    # as_researched writes research's spelling.
    approved_album_spelling: Literal["library_majority", "as_researched"] = "library_majority"
    # 0.7.91, rule (ay): approved library copies whose album, edition or album-artist spelling
    # contradicts a later decision for the same recording are listed by
    # library.approved_contradictions.audit and rewritten in a follow-up through a confirmed
    # preview and execute (rewrite_follow_up), or only listed (report_only: the execute refuses).
    approved_copy_contradictions: Literal["rewrite_follow_up", "report_only"] = "rewrite_follow_up"
    # ---- The approved-contradictions audit: evidence, identity, album rips, tape rips and
    # regional twins ----
    # Which evidence the audit reads for a copy's album: MusicBrainz's release facts (the release
    # group's primary and secondary types and credit, whether the recording is on the original
    # edition, the release-group and original-edition titles, plausible dates; release_facts),
    # else the tags; or only the tags (tags).
    approved_contradictions_evidence: Literal["release_facts", "tags"] = "release_facts"
    # Which copies the audit counts as one recording: each copy and its deciding copy must match
    # directly by an aligned fingerprint (aligned_pair: no chain through a third copy, no merged
    # MusicBrainz recording id alone), or any link of the recording id or a fingerprint chains
    # them (linked).
    approved_contradictions_identity: Literal["aligned_pair", "linked"] = "aligned_pair"
    # Rule (cy): an approved copy inside a complete album rip (five or more files and at least
    # half of its folder share its album and album artist) is left intact and listed for review
    # without a proposal (leave_intact, default, like "Retain full albums"), or rewritten like
    # any other copy (rewrite).
    approved_copy_album_rips: Literal["leave_intact", "rewrite"] = "leave_intact"
    # Rule (cz): an approved copy 4-6 seconds longer than its twin whose fingerprint matches no
    # copy (a radio or tape rip started and stopped by hand) is writeable when no other likely
    # song or album candidate exists, compared by a lead-in/out tolerant segment alignment
    # (writeable), or held for review (hold).
    approved_longer_copy_no_fingerprint: Literal["writeable", "hold"] = "writeable"
    # Rule (dd) (beside rule (ad), album_choice_regional_title): approved regional twins (the
    # same album under two countries' titles): when the editions differ (another release group,
    # another tracklist) both are kept as written; otherwise they follow the original edition
    # (differing_editions_kept); or every twin keeps its written title (keep_written, as rule
    # (ad) alone decides); or every twin follows the original edition (original_edition).
    approved_regional_twins: Literal[
        "differing_editions_kept", "keep_written", "original_edition"
    ] = "differing_editions_kept"
    # 0.7.59: the artist-name unification's own Plex sync changes every Plex field of the files
    # it wrote (title, artist, album artist, album, date and artwork, each from the file) instead
    # of only artist, album artist and album. Plex re-adds a renamed file as a new item and the
    # sync's re-parenting re-groups album containers, so the albums would lose their date and
    # keep stale artwork, which only a second full plex.sync per batch would repair. Off: the
    # artist fields only.
    artist_unify_plex_sync_all_fields: bool = True
    path_update_mode: Literal["standardized", "keep_current"] = "standardized"
    copy_shared_album_images: bool = True
    # 0.9.2: when all songs of an album's folder get one new folder, what else is in it, such as
    # scans, logs and playlists, goes along (application/folder_rest). Off: it stays.
    move_folder_rest: bool = True
    playlist_files_follow_changes: bool = True
    # 0.8.61 (part playlist-index): how a move or rename finds the playlists that name the file.
    # On: the playlist index (application/playlist_index.py) asks each library folder for its
    # stamp and lists only the folders that changed; off: every folder is listed at every search
    # and nothing is kept. The index lists every folder again when its last full listing is
    # older than playlist_index_full_listing_days.
    playlist_index_enabled: bool = True
    playlist_index_full_listing_days: int = Field(default=7, ge=1, le=90)
    # 0.8.64: when the index checks the whole library
    # (application/playlist_check.py). "background": at start-up once it settles, after
    # completed scans and every 6 hours while the app is open and idle; "app_open": once after
    # start-up and after scans; "manual": after scans and on Check for new playlists now. In
    # these three an Apply checks only the moving files' own folders and uses the index for the
    # rest, unless the last whole check is older than 24 hours. "each_apply": every rename or
    # move Apply checks the whole library first (0.8.61 to 0.8.63).
    playlist_index_check_mode: Literal["background", "each_apply", "app_open", "manual"] = (
        "background"
    )
    naming_template: str = "{album_artist}/{album}/{disc_track} - {title}.mp3"
    include_disc_when_single: bool = True
    # 0.7.60: the renderer's own limits for a file name it renders, in characters and in UTF-8
    # bytes (a NAS often allows 255 bytes per name, and a name of three-byte characters can
    # exceed that within 180 characters). A kept current name is the file's own and is not
    # shortened.
    filename_max_characters: int = Field(default=180, ge=32, le=255)
    filename_max_utf8_bytes: int = Field(default=255, ge=64, le=255)
    # 0.7.60: the full-path limit a planned write's paths are checked against (write readiness)
    # and rendered paths are kept within: "auto" (this process's Windows long-path support:
    # 259 characters when it is off), "windows_max_path" (always 259, for a library Windows
    # programs without long-path support also use) or "long_paths" (no full-path limit).
    path_length_limit: Literal["auto", "windows_max_path", "long_paths"] = "auto"
    # 0.8.x (unreleased): a write that would keep a path over
    # the safe length (240 characters below the library root, or the stricter limit of
    # path_length_limit) renames the file to its standard name shortened to fit ("shorten"),
    # or leaves it as it is and skips it with a reason ("skip"); the run goes on either way.
    over_long_paths: Literal["shorten", "skip"] = "shorten"
    # 0.8.37 (part LA): a write that keeps a file's folder (Keep
    # Current, a flat file-name format, a rename) leaves a hidden folder below the library root
    # (a name starting with ".", hidden on a NAS and to Plex) as it is ("keep", default:
    # BeatNeat never renames folders), or moves the file into the folder's visible spelling, each
    # leading "." written as U+2024 ("make_visible": ".Archive" -> "<U+2024>Archive", created when
    # needed; the hidden folder is left in place).
    hidden_folders: Literal["keep", "make_visible"] = "keep"
    artwork_max_dimension: int = Field(default=3000, ge=300, le=10_000)
    artwork_preserve_capped_originals: bool = False
    artwork_folder_image_format: Literal["original", "jpeg"] = "original"
    folder_art_find_album_folders_outside_audit: bool = False
    cover_write_skip_identical: bool = True
    cover_write_keep_larger_existing: bool = True
    artwork_save_back_cover: bool = False
    artwork_save_disc_images: bool = False
    artwork_storefront_country: str = Field(default="", pattern=r"^(?:[A-Z]{2})?$")
    artwork_release_group_enabled: bool = True
    artwork_local_sources_enabled: bool = True
    artwork_plex_source_enabled: bool = False
    fanarttv_enabled: bool = False
    fanarttv_credential_ref: str | None = None
    theaudiodb_enabled: bool = False
    theaudiodb_credential_ref: str | None = None
    artwork_allow_artist_images_without_licence: bool = True
    lastfm_enabled: bool = False
    lastfm_credential_ref: str | None = None
    brave_image_search_enabled: bool = False
    brave_search_credential_ref: str | None = None
    # Discogs master search as an extra original-album catalog for Deep Research;
    # needs a Discogs personal access token.
    discogs_search_enabled: bool = False
    discogs_credential_ref: str | None = None
    # ---- Discogs release data as proof and the performer/composer credit model ----
    # docs/album-choice-rules.md. The research settings (all but the two *_full_auto ones and
    # the cover) join the research stamp.
    # Discogs release data (a master's sides and year, its main release's formats, label and
    # catalog number) prove a pre-1965 single, LP or 78 MusicBrainz lacks: "propose" offers that
    # release for Review, "corroborate_only" only adds Discogs evidence to MusicBrainz's
    # proposals of the same release, "off" ignores them. Needs the Discogs catalog and its token.
    discogs_release_proof: Literal["propose", "corroborate_only", "off"] = "propose"
    # The latest year a Discogs single or LP counts as proof (pre-1965 by default).
    discogs_release_proof_last_year: int = Field(default=1964, ge=1900, le=2100)
    # A 78 (format Shellac) counts as proof whatever its year.
    discogs_release_proof_78s_any_year: bool = True
    # Full Auto never writes a Discogs-only proposal ("review_only"); "automatic" lets it write a
    # single whose Discogs proof is complete (format, label and catalog number, date, the song's
    # side and length, the only single of its year, no album carrying the song) through the
    # normal single-only rules.
    discogs_release_proof_full_auto: Literal["review_only", "automatic"] = "review_only"
    # Discogs master and release lookups one track may cost (1 request/s; cached for a year);
    # 0 reads only cached Discogs data.
    discogs_release_proof_requests: int = Field(default=2, ge=0, le=6)
    # The song's Discogs length agrees within this many seconds of the file's (a complete proof
    # needs it); a side more than 15 s or a tenth of the file's length away is another recording.
    discogs_release_proof_length_tolerance_seconds: int = Field(default=3, ge=1, le=15)
    # An LP counts "after_single" (only when Discogs also proves the act's single and the LP came
    # within the singles window after it), "any_tracklist" (any LP of the act listing the song,
    # also before any single) or never ("singles_only").
    discogs_release_proof_albums: Literal["after_single", "any_tracklist", "singles_only"] = (
        "after_single"
    )
    # The most Discogs proposals offered together (other singles of the first year, the single
    # beside its LP).
    discogs_release_proof_alternatives: int = Field(default=3, ge=1, le=5)
    # A Discogs proposal's cover comes from that Discogs release's or master's own images
    # ("discogs_images"; Discogs' artwork policy decides which are allowed), or the usual
    # discovery only ("off").
    discogs_release_proof_cover: Literal["discogs_images", "off"] = "discogs_images"
    # The artist tag names the song's composer (the composer tag names it, MusicBrainz's work
    # relationships do, or a classical composer): "propose_performer" proposes the performer the
    # file's fingerprint names, "report_only" only holds proposals crediting the composer for
    # Review, "off" leaves credits as they are.
    credit_model_composer_artist: Literal["propose_performer", "report_only", "off"] = (
        "propose_performer"
    )
    # A classical recording's artist: its performer (default), its composer, or "composer;
    # performer".
    credit_model_classical_artist: Literal["performer", "composer", "composer_performer"] = (
        "performer"
    )
    # The composer field of a credit-model proposal: the tagged composer joins the file's
    # composers ("move_artist") or the file's composer field stays ("keep_current").
    credit_model_composer_field: Literal["move_artist", "keep_current"] = "move_artist"
    # Full Auto never writes a credit-model proposal ("review_only"); "automatic" lets it write
    # the performer the fingerprint names when no other performer fits.
    credit_model_full_auto: Literal["review_only", "automatic"] = "review_only"
    # MusicBrainz's work relationships (composer, lyricist, writer) of the fingerprint's
    # recordings: read when cached ("cached_only"), also requested ("fetch", at most two per
    # track at MusicBrainz's 1 request/s), or never ("off").
    credit_model_work_lookups: Literal["cached_only", "fetch", "off"] = "cached_only"
    fill_missing_disc_titles: bool = False
    classical_work_tags: bool = False
    fill_missing_conductor: bool = False
    # 0.9.8: the orchestra and the soloists of the approved recording, like the conductor.
    fill_missing_orchestra: bool = False
    fill_missing_soloists: bool = False
    # The fingerprint recording's length must be within this many seconds of the file's.
    credit_model_length_tolerance_seconds: int = Field(default=3, ge=1, le=15)
    # Extra composer names (comma-separated) read like the built-in classical composers.
    credit_model_composer_names: str = ""
    allow_web_artwork_in_full_auto: bool = False
    artwork_max_parallel_sources: int = Field(default=6, ge=1, le=8)
    # 0.7.65: artwork discovery always asks the Discogs releases the exact MusicBrainz releases
    # link for their images (a pre-LP single's label scan), not only when fewer than three covers
    # were found. The default of artwork.discover's include_linked_discogs; off by default, as
    # each discovery then makes up to three more rate-limited MusicBrainz and Discogs requests.
    artwork_include_linked_discogs: bool = False
    # 0.7.70: ... and for a single, an EP or a release before 1970 the linked Discogs releases
    # are always asked (a pre-LP single's label scan or picture sleeve), whatever the setting
    # above; an explicit include_linked_discogs false still turns it off for one search. Off:
    # only the setting above (or fewer than three covers) asks them.
    artwork_linked_discogs_for_singles: bool = True
    # 0.7.70: for a single or an EP, Discogs is also searched for the song's 7-inch, 10-inch, 45
    # or 78 rpm releases (their sleeve or label image), not only album masters. Needs the
    # Discogs catalog (discogs_search_enabled) and its token. Off: album masters only.
    artwork_discogs_single_search: bool = True
    # 0.7.87: originals on Discogs that only a reviewer's album search finds would otherwise
    # leave a candidate with no cover. A discovery for a researched candidate also asks the
    # Discogs sources a reviewer's album search asks (the linked Discogs releases whatever the
    # cover count, the Discogs album masters of its album, the single search for a release
    # before 1970): for artwork.discover / discover_many (review_discovery, the default), for
    # every candidate discovery including research and Full Auto's own (always), or never
    # (never).
    artwork_candidate_discogs_sources: Literal["review_discovery", "always", "never"] = (
        "review_discovery"
    )
    # 0.7.87: a release titled "A-Side / B-Side" is searched on Discogs by its A-side too (as
    # an album master and as a single): Decca 18699 is "Till the End of Time" there, Parlophone
    # 45-R 4708 "Lonely Pup (In a Christmas Shop)". Off: only the full title.
    artwork_a_side_album_search: bool = True
    # 0.7.71: the single search's choices, tuned on real Discogs responses. At most this many
    # Discogs searches per single (1 request/s; cached queries are free): format=Shellac with the
    # original year (up to 1959), format=Single with the year, the unfiltered query, then
    # format=Shellac of any year; the search stops once an original single is found.
    artwork_discogs_single_requests: int = Field(default=3, ge=1, le=6)
    # An EP of the song: ranked after the singles and 78s ("after_singles"), with them
    # ("with_singles") or never offered for a single ("never"). An EP's own search always
    # prefers EPs.
    artwork_discogs_single_eps: Literal["after_singles", "with_singles", "never"] = "after_singles"
    # A release Discogs marks Reissue, Repress or Remastered is left out when the original year
    # is known. On: offered after the originals. Unofficial releases are never offered.
    artwork_discogs_single_offer_reissues: bool = False
    # An undated release is offered only when no dated one is found, ranked last. Off: never.
    artwork_discogs_single_offer_undated: bool = True
    # A release more than this many years after the original year is left out (a later
    # pressing); default two.
    artwork_discogs_single_year_window: int = Field(default=2, ge=0, le=10)
    # The pressing countries ranked first after the release's own (Discogs names, in order;
    # at most eight, comma-separated; empty: only the release's own country).
    artwork_discogs_single_countries: str = "US, UK"
    # 0.7.71: when the cover Full Auto would embed for a single, an EP or a release before 1970
    # is a store graphic (non_original store_graphic: no image of the release shows its design),
    # "keep_current" keeps the file's current cover (a file without one gets the graphic),
    # "never_embed" never embeds the graphic, "embed" embeds it. "hold" holds the whole track
    # for a reviewer's cover with nothing written (outcome store_graphic_cover_held; decided
    # before Full Auto's own approval), and "hold_cover" writes the tags and holds only the
    # cover. 0.7.72: "hold" means the whole-track hold, also in a saved 0.7.71 document or
    # profile, where it meant what "hold_cover" means now. A reviewed cover (artwork_choices, a
    # cover decision) and a reviewer's cover-only write are the reviewer's.
    full_auto_store_graphic_cover: Literal[
        "keep_current", "never_embed", "embed", "hold", "hold_cover"
    ] = "keep_current"
    # 0.7.72: an album change that keeps an old compilation cover is flagged. A written album
    # change whose file keeps its previous album's cover because of full_auto_store_graphic_cover
    # (the current cover kept instead of a store graphic, or the cover held with "hold_cover")
    # is flagged as the previous album's cover ("flag": artwork_stale, attention, the artwork
    # retry list), as every other route that keeps an old cover is. "report": only the
    # store-graphic warning.
    full_auto_store_graphic_album_change: Literal["flag", "report"] = "flag"
    # 0.7.69: edition-aware cover ranking. A store's explicit or clean edition that is not the
    # candidate's ranks below the one that is (Deezer explicit_lyrics, Apple
    # collectionExplicitness; the edition the candidate or the file names, else the one the
    # candidate release's own archive front shows); within one design an entry titled
    # Remastered/Expanded/Deluxe/Bonus Track Version/Anniversary ranks below the original
    # edition's copy even when that is a (non-tiny) scan; a Cover Art Archive scan whose
    # comment names a sticker, obi or hype sticker ranks down; and
    # a store graphic of a pre-1970 single ranks below the release's own Cover Art Archive or
    # Discogs image. Off: none of these edition preferences apply.
    artwork_edition_ranking: bool = True
    # 0.7.90, rule (an): an album's front cover comes from an edition of the album's original
    # country (its earliest official release's country) whenever one is usable; another
    # country's issue ranks below every usable original-country front and is offered only when
    # nothing else is usable (original_country), or a cover's country does not matter
    # (any_country).
    artwork_original_country_front: Literal["original_country", "any_country"] = "original_country"
    # 0.7.90, rule (as): on a kept row (the reviewer kept the tags, or Full Auto keeps the
    # album), a reviewed cover replaces the file's current cover only when the current one is
    # wrong or missing: not when the reviewed cover is only a larger rendition of the same
    # picture or the pin says it replaces a small or another edition's cover
    # (wrong_or_missing); or in every case (also_small_or_foreign). A small reviewed cover is
    # then no upgrade candidate (artwork.cover_upgrades.*).
    reviewed_cover_replace_on: Literal["wrong_or_missing", "also_small_or_foreign"] = (
        "wrong_or_missing"
    )
    embed_artwork: bool = False
    confirm_artwork_replacement: bool = False
    # Keep existing ranking until the user opts in. Replacement evidence only applies
    # to unattended high-confidence choices, never to a reviewer's explicit picture.
    artwork_selection: Literal["ranked", "manual", "high_confidence"] = "ranked"
    artwork_replacement: Literal["higher_confidence", "better_quality"] = "higher_confidence"
    # A suggestion for the manual preview. A saved choice never authorizes extra files.
    artwork_scope: Literal["ask", "selected", "album"] = "ask"
    write_confirmation_policy: Literal["current", "always", "significant", "approved"] = "current"
    apply_changes_immediately: bool = False
    # 0.8.61: how long one step of the checks before an
    # Apply (reading the file, the rehearsal, the playlist search, the recovery folder count)
    # may run without progress before the desktop stops the checks; nothing is written then.
    apply_checks_stall_minutes: int = Field(default=5, ge=1, le=60)
    backup_strategy: Literal["full_file", "database_history"] = "full_file"
    backup_directory: str | None = None
    # Full Auto keeps the existing one-run offer until a different response is chosen.
    full_auto_recovery_response: Literal["current", "pause", "cleanup", "secondary"] = "current"
    secondary_recovery_directory: str | None = None
    local_removal_destination: Literal["managed_recovery", "windows_recycle_bin"] = (
        "managed_recovery"
    )
    # A truncated final MP3 frame (audio-integrity "fail"): trim it before writing (default),
    # write tags without touching the audio, or skip the source.
    truncated_frame_handling: Literal["repair", "write_as_is", "skip"] = "repair"
    # 0.8.x (part D): an MP3 whose only integrity finding is a wrong duration header
    # (``duration_header_wrong``: its frames are complete but readers take a wrong length, bit
    # rate or sample rate from its start): Full Auto rewrites the header just before it writes
    # the file (default, like truncated_frame_handling), writes it as it is, or skips it.
    duration_header_handling: Literal["repair", "write_as_is", "skip"] = "repair"
    # 0.8.61: what Review's Apply (one track, a batch, an
    # album, the automation interfaces) does with an approved file whose integrity audit found
    # damage. "repair_first": when the app's lossless repairs (the final-frame trim, the duration
    # header repair, the FLAC repair) can fix every finding, the Apply preview lists the repair
    # as its own step, the repair runs through its own verified transaction, the file is checked
    # again and the tags are written only when the check passes; other damage is skipped with its
    # reason. "skip": every such file is skipped with its reason.
    approved_damage_handling: Literal["repair_first", "skip"] = "repair_first"
    # A response to an already refused file. No value authorizes a retry.
    external_edit_response: Literal["skip", "rescan", "ask"] = "skip"
    # 0.8.63: what Review's Apply does with an approved file of
    # MPEG Layer II audio under an .mp3 name (no damage, but tags under an .mp3 name are written
    # only to Layer III audio). "leave_out" (default): the file is left out and the reason names
    # the MPEG Layer II conversion. "convert_first": the Apply preview lists the conversion as its
    # own step (lossy, with the source and target bitrates), the file is converted through
    # library.mp2_in_mp3's own transaction, checked again, and the tags are written; only while
    # mp2_in_mp3_container is convert_to_mp3 and ffmpeg has libmp3lame (otherwise the file is left
    # out with that reason).
    approved_layer_ii_handling: Literal["leave_out", "convert_first"] = "leave_out"
    backup_retention_days: int = Field(default=30, ge=1, le=3650)
    recovery_limit_mode: Literal["disabled", "file_count", "disk_space", "both"] = "both"
    recovery_max_file_count: int = Field(default=3_000, ge=1, le=1_000_000)
    recovery_max_bytes: int = Field(default=5 * 1024**3, ge=1, le=1024**5)
    recovery_min_free_percent: int = Field(default=5, ge=0, le=50)
    # 0.7.88: a recovery limit proposed from the recovery volume
    # (application/recovery_limit.py): the folder's usage plus this share of the volume's free
    # space beyond the low-disk reserve, rounded down. Bounded below 100 so the proposal can
    # never use all available space.
    recovery_limit_proposal_share_percent: int = Field(default=50, ge=1, le=90)
    # 0.7.88: "manual": the saved limits apply (a value above the proposal is allowed, with a
    # warning); "follow_proposal": each capacity check enforces the proposal of its own
    # measurement instead (never more).
    recovery_limit_sizing: Literal["manual", "follow_proposal"] = "manual"
    # 0.7.93: a walk of a large recovery folder on a NAS can take longer than its figures stay
    # fresh, so every capacity check would walk and concurrent writes would sit idle. How a
    # write's recovery capacity check measures the folder:
    # background_refresh answers from the last walk plus the writes allowed since while a
    # background walk refreshes the figures every recovery_usage_refresh_minutes (stale figures
    # only with recovery_usage_headroom_percent below every limit; near a limit, without figures,
    # past the hard maximum age max(4 x refresh, 60 min) and for every refusal the folder is
    # walked first); walk_when_stale walks when the figures are 120 s old (the age counted from
    # the walk's end); walk_every_check walks each time. Machine-local.
    recovery_usage_check: Literal["background_refresh", "walk_when_stale", "walk_every_check"] = (
        "background_refresh"
    )
    recovery_usage_refresh_minutes: int = Field(default=15, ge=1, le=120)
    recovery_usage_headroom_percent: int = Field(default=10, ge=1, le=50)
    # The legacy WAV and Shorten preset converts them to
    # FLAC losslessly (verified), and move the converted originals to managed recovery.
    lossless_conversion_enabled: bool = True
    lossless_conversion_replace_originals: bool = True
    flac_compression_level: int = Field(default=8, ge=0, le=8)
    conversion_workers: int = Field(default=8, ge=1, le=32)
    conversion_location: Literal["beside", "mirror_tree", "replace", "export_only"] = "beside"
    conversion_export_by_album: bool = False
    conversion_cover_max_dimension: int = Field(default=0, ge=0, le=10_000)
    ffmpeg_executable: str = Field(default="ffmpeg", min_length=1, max_length=4096)
    # 0.8.61: a WAV tag write also gives the RIFF INFO list the written title, artist, album,
    # date, genre and track (on), or writes the ID3 chunk only and keeps the INFO list byte for
    # byte (off). Bound into each write plan (ManagedID3Values.riff_info).
    wav_riff_info_tags: bool = True
    # 0.8.61: how those INFO texts are stored: Windows-1252 where every character fits, else
    # UTF-8 (windows_compatible, what Windows File Explorer reads), or always UTF-8 (utf8).
    wav_riff_info_text: Literal["windows_compatible", "utf8"] = "windows_compatible"
    # 0.8.61: what Full Auto and library.process do with WAV files: convert them to FLAC first
    # (convert_to_flac, the lossless conversion rules), or research and tag them in place like
    # any other Library track (tag_in_place).
    wav_processing: Literal["convert_to_flac", "tag_in_place"] = "convert_to_flac"
    # 0.8.62: a Matroska or WebM write in the Matroska tag layout also writes the names FFmpeg
    # reads for the album (on: ALBUM, ALBUM_ARTIST, DATE and DISC in the album tag, and the disc
    # number as DISC only), or writes the Matroska names only (off). Bound into each write plan
    # (ManagedID3Values.matroska_ffmpeg_names).
    matroska_ffmpeg_names: bool = True
    # 0.8.62: every .webm and audio-only .mkv Library file is proposed the .mka name in its
    # folder (on), the extension Plex, Jellyfin, Emby and Navidrome import, through
    # library.content_mismatch (Tools > Files named as another format; a filename-only rename
    # with a verified backup and Undo); or no such file is proposed a new name (off, default).
    matroska_rename_to_mka: bool = False
    # 0.7.54: every Apply records the source's tags (compactly, in its journal), so a loss of
    # data a write did not manage stays recoverable under "Database history only" backups.
    journal_tag_before_state: bool = True
    # 0.7.55: a repair or unification preview rehearses each MP3/MP2 tag write in memory (the
    # writer's own frame changes, save and checks), so a write the staged copy would refuse for
    # a cause in the tags is refused before any file is written instead of at execute.
    rehearse_tag_writes: bool = True
    tag_editor_enabled: bool = False
    tag_names_allow_overwrite: bool = False
    # 0.8.58: the most tracks one tag edit may preview; None is Unlimited. An edit of more than
    # 256 tracks is previewed and written in chunks on the job runner (Pause, Stop, Continue)
    # with one confirmation and one Undo for the whole edit.
    tag_editor_batch_size: int | None = Field(default=50, ge=1, le=TAG_EDITOR_BATCH_SIZE_MAX)
    tag_editor_custom_fields: list[CustomTagName] = Field(
        default_factory=list, max_length=MAX_CUSTOM_FIELDS
    )
    # 0.7.55: when a batch write is refused for an exact value (a credits repair's frame or
    # field), every other file of the batch whose plan writes that value is left out with it,
    # so one refused class costs one isolation round, not all of them.
    isolate_failure_class: bool = True
    # 0.7.55: review.approve_values on a track that was never identified records a minimal
    # manual identification run (no research, no provider request) instead of refusing.
    approve_values_without_research: bool = True
    review_garbled_letters: bool = False
    tag_import_blank_cells: Literal["keep", "clear"] = "keep"
    # 0.7.56: a credits repair restores, exactly, the genres an earlier ID3v2.3 save joined
    # with "/" (the evidence's genre frame); the first becomes the managed genre, as the reader
    # read it before that save. Off: they stay joined, named ``genre_values_joined``.
    credits_restore_genres: bool = True
    # 0.7.56: a credits repair restores the ID3v1 trailer comment an earlier save emptied
    # (Mutagen rebuilt the trailer from the ID3v2 frames). Off: named ``id3v1_comment``.
    credits_restore_id3v1_comment: bool = True
    # 0.7.57: removing a COMM:ID3v1 Comment:eng frame an earlier write copied from the ID3v1
    # trailer, when an earlier save also emptied the trailer's comment (the frame is then the
    # file's only copy): the same write puts the evidence's comment back into the trailer
    # exactly and removes the frame. Off: such files are named trailer_comment_emptied and kept.
    comment_frames_restore_trailer: bool = True
    # 0.7.61: duplicate copies of one recording (library.duplicates.*). After the audio quality
    # (lossless, effective bit rate, integrity verdict), the copy under the earliest folder of
    # this list is kept; "*" stands for every folder the list does not name.
    duplicate_copies_location_priority: list[str] = Field(
        default_factory=lambda: list(DEFAULT_LOCATION_PRIORITY), min_length=1, max_length=32
    )
    # 0.7.61: whether the bit rate (default) or the integrity verdict decides first after
    # lossless.
    duplicate_copies_quality_order: Literal[
        "lossless_bitrate_integrity", "lossless_integrity_bitrate"
    ] = "lossless_bitrate_integrity"
    # 0.7.61: a fingerprint or recording-id proof needs the durations within this many seconds.
    duplicate_copies_duration_tolerance_seconds: float = Field(default=2.0, ge=0.0, le=10.0)
    # 0.7.61: the weakest proof a removal accepts: identical audio only, also the same stored
    # fingerprint, or also the same reviewed MusicBrainz recording (every proof).
    duplicate_copies_required_proof: Literal["identical_audio", "fingerprint", "recording"] = (
        "recording"
    )
    # 0.7.61: before a removal, the removed copy's reviewed metadata is written to a kept copy
    # whose tags were never reviewed (the metadata transaction, preview and confirmation).
    duplicate_copies_carry_metadata: bool = True
    duplicate_copies_compare_after_scan: bool = True
    duplicate_copies_collect_steps: bool = True
    duplicate_copies_remember_exclusions: bool = True
    duplicate_copies_offer_album_override: bool = True
    duplicate_copies_pattern_pilot_groups: int = Field(default=50, ge=1, le=256)
    duplicate_copies_compact_threshold: int = Field(default=6, ge=2, le=30)
    # 0.7.61: the most audio one duplicates audit reads in full to compare copies (a
    # whole-library audit can otherwise read hundreds of gigabytes).
    duplicate_copies_max_hashed_gb: int = Field(default=1000, ge=1, le=4096)
    # 0.7.61: a removal removes copies of one album only (one folder, or the same album title;
    # default) or copies across albums too (a compilation's copy of an album track).
    duplicate_copies_album_scope: Literal["same_album", "any_album"] = "same_album"
    # 0.7.63: within one location of the priority, the copy whose folder fits its own tags (its
    # album's folder below its artist's, its album's, its artist's) is kept before one in a
    # scrambled iPod folder (F00-F99) or another album's folder, ahead of the reviewed tags, the
    # standard name and the shorter path. Off: the reviewed tags, the standard name and the
    # shorter path decide.
    duplicate_copies_prefer_fitting_folders: bool = True
    # 0.7.66: whole albums are kept together. A copy in a folder that holds a whole album (every
    # track 1..N of each disc under one album tag) is never removed for a loose copy (a better
    # loose copy is kept too), and of two or more whole copies of one album the best album is
    # kept whole and a losing album is removed whole, only when every one of its tracks has a
    # proven copy in the kept album (otherwise both are kept). Off: each track is decided on its
    # own.
    duplicate_copies_keep_whole_albums: bool = True
    # 0.7.66: the fewest tracks a folder's album must have to count as a whole album.
    duplicate_copies_whole_album_min_tracks: int = Field(default=4, ge=2, le=99)
    # 0.7.66: a copy under a sync tool's version or backup folder (GoodSync _gsdata_ / _saved_,
    # Syncthing .stversions, a NAS or Windows recycle bin, a snapshot folder) ranks last in the
    # folder fit, like a scrambled iPod folder. Off: such folders are judged by their names.
    duplicate_copies_rank_sync_backups_last: bool = True
    # 0.7.68: the duplicate removal's metadata carry holds back (carry_held_compilation) a
    # removed copy's reviewed album that is a compilation: album artist Various Artists, a
    # compilation release type the tool knows (the MusicBrainz release type it wrote, the
    # approved release's MusicBrainz secondary type) or a DJ/promo/compilation series
    # (domain/duplicate_copies.COMPILATION_SERIES). Exception: the kept copy's own tags are a
    # compilation too and the values come from an explicit reviewer approval. Off: such an
    # album is carried like any other.
    duplicate_copies_carry_skip_compilations: bool = True
    # 0.7.85: a song kept both lossless and lossy keeps one copy of each format class.
    # per_format_class keeps the best lossless (FLAC, WAV, AIFF, APE, ALAC, WMA Lossless) and
    # the best lossy (MP3, AAC, Ogg Vorbis, WMA, MP2) copy of a song when it has both, each class
    # ranked by the usual rule, and removes any further redundant copies; of whole albums, the
    # best lossless album and the best lossy album are kept whole. single_best: one copy
    # (lossless wins).
    duplicate_copies_keep_per_format_class: Literal["per_format_class", "single_best"] = (
        "per_format_class"
    )
    # 0.7.85: two rips of one recording (another encoder, bit rate or format) never share a
    # fingerprint digest, so the duplicates audit would leave them unproven. measure:
    # look-alikes whose durations, versions and channels agree are compared by their Chromaprint
    # fingerprints (the stored one, else one fpcalc measures in memory, nothing stored) and a
    # match proves them copies (matching_fingerprint); stored: only stored fingerprints are
    # compared; off: no acoustic comparison.
    duplicate_copies_acoustic_match: Literal["measure", "stored", "off"] = "measure"
    # 0.7.89: a removed copy's Plex playlist entries point to a retained copy, by default the
    # highest-quality (lossless) one, optionally the smaller lossy one. lossless: the best
    # retained lossless copy (the quality model's highest), else the retained copy it was
    # removed for; lossy: the best retained lossy copy, else that copy; same_class: the retained
    # copy of the removed copy's own format class. Every removal path (single, planned batches,
    # re-audit swaps, whole albums) and plex.playlists.duplicate_removals.* use it.
    duplicate_copies_playlist_target: Literal["lossless", "lossy", "same_class"] = "lossless"
    # 0.7.98: a removal loses no ratings, plays, collections or tags. Before a removal each
    # removed copy's Plex user data (rating, plays, last played, skips, collections, labels,
    # user-edited moods and genres) and its file rating / play-count frames go into the removal
    # journal and are carried to a retained copy, journaled and undone by
    # library.duplicates.restore and library.recovery.restore. carry_or_refuse: a group whose
    # user data cannot be carried (Plex does not answer, the retained copy is not in Plex, its
    # write is refused) is refused with the reason, like playlists_unreadable;
    # carry_best_effort: removed anyway, the rest reported; off: not read.
    duplicate_copies_carry_user_data: Literal["carry_or_refuse", "carry_best_effort", "off"] = (
        "carry_or_refuse"
    )
    # 0.7.98: which retained copy receives it: the one the playlist entries go to
    # (duplicate_copies_playlist_target) or the one the removed copy was removed for.
    duplicate_copies_user_data_target: Literal["playlist_target", "same_class"] = "playlist_target"
    # 0.7.98: a rating the retained copy already has stays (prefer_kept); prefer_highest: the
    # higher; prefer_removed: the removed copy's. Plex ratings and file rating frames alike.
    duplicate_copies_user_data_rating: Literal[
        "prefer_kept", "prefer_highest", "prefer_removed"
    ] = "prefer_kept"
    # 0.7.98: play counts: add (the plays of both copies), highest, off. Plex has no setter:
    # each play is one /:/scrobble and the last-played time becomes the carry's time.
    duplicate_copies_user_data_play_counts: Literal["add", "highest", "off"] = "add"
    # 0.7.98: Plex tags: user_added (collections, labels, moods and genres Plex marks as
    # user-edited), collections_labels, all, off.
    duplicate_copies_user_data_tags: Literal["user_added", "collections_labels", "all", "off"] = (
        "user_added"
    )
    # 0.7.98: file rating / play-count frames: same_or_fmps (same tag system by player; another
    # tag system's as the FMPS frames), same_format_only, off.
    duplicate_copies_user_data_file_frames: Literal["same_or_fmps", "same_format_only", "off"] = (
        "same_or_fmps"
    )
    # 0.7.90: a re-audit swap decided by the tie-breaks alone, or only by a truncated final
    # frame (which the tool repairs on its next write), is churn. library.duplicates.reaudit.*
    # leaves such past removals as they are (verdicts tie_break_only and truncated_frame_only,
    # listed and counted, never restored). Off: they are swapped.
    duplicate_reaudit_skip_tie_break_swaps: bool = True
    duplicate_reaudit_skip_truncated_frame_only: bool = True
    # 0.7.88: detailed compares the copies of each format class by their audio-quality profiles
    # (domain/audio_quality), so the quality of lossy and lossless formats counts: the factors
    # below in order, each with a tie band, then the location priority and the tie-breaks;
    # basic is the plain ranking (lossless, bit rate, integrity).
    duplicate_copies_quality_model: Literal["detailed", "basic"] = "detailed"
    # 0.7.88: the detailed model's factors in order (any subset; DRM-protected copies always
    # lose, the format class always comes first).
    duplicate_copies_quality_factors: list[str] = Field(
        default_factory=lambda: list(QUALITY_FACTORS), max_length=len(QUALITY_FACTORS)
    )
    # 0.7.88: effective (MP3-equivalent) bit rates within this share of the best tie.
    duplicate_copies_quality_bitrate_band_percent: int = Field(default=10, ge=0, le=50)
    # 0.7.88: comparable counts a VBR or ABR copy's average bit rate with the credit below, so
    # it beats a CBR copy of a comparable rate (LAME V0 at 245 kbps counts as 306: over CBR 256,
    # a tie with CBR 320 that VBR then wins); tie_only: VBR wins only a bit rate tie; off: no
    # preference.
    duplicate_copies_quality_vbr_preference: Literal["comparable", "tie_only", "off"] = "comparable"
    duplicate_copies_quality_vbr_credit_percent: int = Field(default=25, ge=0, le=100)
    # 0.7.88: a lossy codec's bit rate counts as this percentage of an MP3's.
    duplicate_copies_quality_codec_equivalence: dict[str, int] = Field(
        default_factory=lambda: dict(DEFAULT_CODEC_EQUIVALENCE)
    )
    # 0.7.88: how far below its format's (or claimed bit rate's) cutoff a brick-wall lowpass
    # must lie to count as a transcode: conservative 3 kHz, balanced 2 kHz, aggressive 1 kHz;
    # off: never.
    duplicate_copies_transcode_sensitivity: Literal[
        "off", "conservative", "balanced", "aggressive"
    ] = "balanced"
    lossy_origin_duplicate_ranking: bool = False
    # 0.7.88: a copy with this many clipped runs a minute or more counts as clipped (unclipped
    # masters measure about 0-1, loud ones 10-40 from a lossy decoder's overs, brick-walled ones
    # several hundred).
    duplicate_copies_quality_clipping_per_minute: float = Field(default=50.0, ge=0.5, le=10_000.0)
    # 0.7.88: a copy this many LU below its group's median loudness is a quiet (bad) rip.
    duplicate_copies_quality_quiet_margin_lu: float = Field(default=10.0, ge=1.0, le=40.0)
    # 0.7.88: dynamic ranges (DR meter) within this many dB tie.
    duplicate_copies_quality_dr_margin_db: float = Field(default=3.0, ge=0.5, le=20.0)
    # 0.7.96, rule (dc): remasters usually have better audio. A copy from a remaster (its album,
    # title or edition names a remaster) wins when the measured quality factors tie, before the
    # location priority (after_measured), or the remaster is no evidence (off).
    duplicate_copies_quality_remaster: Literal["after_measured", "off"] = "after_measured"
    # 0.8.36 part DQ: a repairable integrity finding (a truncated final frame, a wrong duration
    # header, which BeatNeat repairs losslessly) never keeps a clearly worse copy.
    # repair_better_copy: a copy whose only findings are repairable counts as repaired when it is
    # clearly better than every copy of its format class without a finding (the bit-rate steps
    # below, or no transcode signs where they all have them); lossless always outranks lossy.
    # prefer_no_repair: the finding ranks below a clean copy whatever the quality (0.8.35).
    duplicate_copies_repairable_defects: Literal["repair_better_copy", "prefer_no_repair"] = (
        "repair_better_copy"
    )
    # 0.8.36 part DQ: how many steps of the MP3 bit-rate ladder (... 96, 112, 128, 160, 192, 224,
    # 256, 320 kbps; the MP3-equivalent rate) a repairable copy must be above the best clean copy
    # to be kept and repaired; 0: a repairable finding never decides on its own.
    duplicate_copies_repair_bitrate_steps: int = Field(default=1, ge=0, le=6)
    # 0.8.36 part DQ: a repairable copy without transcode signs is kept over clean copies that all
    # show them (decoded profiles needed).
    duplicate_copies_repair_over_transcode: bool = True
    # 0.8.36 part DQ: a kept copy's repairable finding is repaired with the removal or the
    # re-audit's swap (the existing repairs: verified backup, receipt; Undo with full-file
    # backups); leave: kept as it is (the next write of the file repairs it).
    duplicate_copies_repair_kept_copies: Literal["repair", "leave"] = "repair"
    # 0.8.36 part DQ: a duplicate is removed only when the fingerprints agree. fingerprints_agree:
    # copies proven by the same reviewed MusicBrainz recording are compared by their Chromaprint
    # fingerprints too (a match, or the segmented comparison); without fingerprints, or when they
    # differ, the copies are not removed. recording_id: the recording id alone proves them (0.8.35).
    duplicate_copies_recording_proof: Literal["fingerprints_agree", "recording_id"] = (
        "fingerprints_agree"
    )
    # 0.8.36 part DQ: the windowed comparison's "same take, another mix" verdict (every window
    # close but few matching, at one shift): different_recording keeps such copies apart;
    # same_recording lets the segmented comparison prove them copies.
    duplicate_copies_other_mix: Literal["different_recording", "same_recording"] = (
        "different_recording"
    )
    # 0.8.61. Under leave_out,
    # a file with a video track (an MP4 or M4A music video) is never
    # grouped, ranked, kept or removed as a copy of a song; it stays in Library, writable as
    # before (application/video_tracks). include: compared like any other file (0.8.60).
    duplicate_copies_video_tracks: Literal["leave_out", "include"] = "leave_out"
    # 0.9.11: copies the Sound workshop made of a song that is still there. leave_alone (default):
    # shown beside it, never ticked by itself; like_any_other: the usual rules decide, and a copy
    # that was enhanced or made from a lossy song never ranks above its original. Everywhere that
    # suggests or removes copies.
    duplicate_copies_sound_workshop: Literal["leave_alone", "like_any_other"] = "leave_alone"
    # 0.8.36 part DQ: the re-audit's swaps go to a reviewed list (library.duplicates.reaudit
    # .propose / .decide) and its execute carries out only approved ones (approved_proposals);
    # confirmed_page: the execute carries out every actionable group of a confirmed preview page
    # (0.8.35).
    duplicate_reaudit_confirm_review: bool = True
    duplicate_reaudit_execute: Literal["approved_proposals", "confirmed_page"] = (
        "approved_proposals"
    )
    # 0.8.59: when a past removal's copy is no longer in managed recovery, the re-audit looks for
    # it at the same relative path in the mirror folders (backup_compare_mirror_roots, else
    # genre_restore_mirror_roots). exact_only: it uses a copy proven to be the removed file (its
    # recorded size and SHA-256, or size and fingerprint); exact_and_originals also accepts a
    # backup original with older tags as a read-only stand-in for the removed file's audio.
    # Propose only a different recording or clearly better audio. Restore only approved copies.
    # off: only managed recovery is used.
    duplicate_reaudit_use_backup_copies: Literal["off", "exact_only", "exact_and_originals"] = (
        "exact_and_originals"
    )
    # 0.7.88: decoded analysis (ffmpeg) of library.audio_quality.*; off: header facts only.
    duplicate_copies_analysis_enabled: bool = True
    # 0.7.88: seconds decoded per file (three windows: start, middle, end); 0: the whole file
    # (also checks a FLAC's MD5 and finds dropouts anywhere).
    duplicate_copies_analysis_seconds: int = Field(default=0, ge=0, le=1_800)
    # 0.7.88: files library.audio_quality.analyze/.missing analyse at once, each in a worker
    # process (the measurements are pure Python and hold the GIL).
    duplicate_copies_analysis_workers: int = Field(default=3, ge=1, le=32)
    # 0.7.88: what a duplicates audit or preview does for a copy without a cached profile:
    # off: the inventory's facts only; headers: also reads its header (a few kilobytes, kept in
    # memory); decode: also decodes up to duplicate_copies_analysis_preview_max_files copies per
    # call in memory (nothing is stored by a preview).
    duplicate_copies_analysis_on_preview: Literal["off", "headers", "decode"] = "headers"
    duplicate_copies_analysis_preview_max_files: int = Field(default=32, ge=1, le=1_024)
    # 0.7.88: folders (a name anywhere in a path, or a folder path) whose files
    # library.audio_quality.missing leaves out.
    duplicate_copies_analysis_skip_folders: list[str] = Field(default_factory=list, max_length=64)
    # 0.7.54: multi-client access to the running automation API. The API server publishes its
    # bearer token to a file only the signed-in user can read (default
    # automation-api-token.txt in the selected application folder, with a connection file
    # automation-api.json beside it), and a playback-only token beside it; a client bridge
    # retries for ``automation_client_retry_seconds`` while the server restarts.
    automation_token_file_enabled: bool = True
    automation_token_file: str | None = None
    automation_playback_token_enabled: bool = True
    automation_playback_token_file: str | None = None
    automation_client_retry_seconds: int = Field(default=45, ge=0, le=600)
    # 0.8.62 (T0913, Review in a browser; all machine-local). Whether the automation API server
    # also serves Review to a browser on this computer, on its own loopback port: "off"
    # (default), "view_only" or "decisions" (Approve, Keep as is, Skip and Undo decision). A
    # mode change ends the browser sessions. The port, the session length and idle limit, job
    # controls, single-key shortcuts, cover thumbnails and full paths shape that page. Apply
    # stays in the desktop.
    browser_review_mode: Literal["off", "view_only", "decisions"] = "off"
    browser_review_port: int = Field(default=8767, ge=1024, le=65535)
    browser_review_session_hours: int = Field(default=12, ge=1, le=12)
    browser_review_idle_minutes: int = Field(default=120, ge=5, le=720)
    browser_review_job_controls: bool = False
    browser_review_single_key_shortcuts: bool = True
    browser_review_cover_thumbnails: bool = True
    browser_review_full_paths: bool = False
    browser_review_apply_enabled: bool = False
    browser_review_apply_verification: Literal["hello", "desktop", "disabled", "no_check"] = "hello"
    browser_review_apply_preview_minutes: int = Field(default=30, ge=1, le=720)
    browser_review_apply_verified_minutes: int = Field(default=15, ge=1, le=720)
    # 0.7.78: a research operation (library.process, library.deep_research, library.identify,
    # library.fingerprint, library.provider_retries.run_due) runs beside a media write in the
    # same server when the files they name are disjoint, sharing the provider rate limiters
    # (automation/lanes.py). Off: research and media writes take turns (a call waiting for the
    # other lane is refused with HTTP 409 lane_busy, a run waits queued).
    research_lane_concurrent: bool = True
    # 0.7.78: how long a finished operation run (operations.runs.*, its items and its result) is
    # kept, counted from when it finished; paused runs are kept until resumed or cancelled.
    operation_run_retention_days: int = Field(default=30, ge=1, le=3650)
    # 0.7.92: a long run should not hold up a server restart. A run a drain paused
    # (`automation drain --stop-runs`, system.drain stop_runs) is resumed by the restarted API
    # server once its startup recovery has finished and it accepts writes (automatic), only when
    # the run resumes without a new preview, exactly as operations.runs.resume would; manual: it
    # stays paused for operations.runs.resume.
    operation_runs_resume_after_restart: Literal["automatic", "manual"] = "automatic"
    # 0.7.93: a short storage outage (a NAS restart, say) must not fail items or call sources
    # unrecoverable that answer again minutes later. How long a run waits for a volume that
    # stopped answering (a transient network error, an unreachable share) before it pauses at
    # the item boundary (stop_reason source_unreachable): four checks with backoff over this many
    # seconds (0: one check, then the pause). Items are never failed for an outage.
    source_outage_wait_seconds: int = Field(default=120, ge=0, le=1800)
    # 0.7.93: a run that paused because its storage stopped answering is resumed by the server
    # once every volume it waited for answers again and the server accepts writes (automatic),
    # or it stays paused for operations.runs.resume (manual).
    operation_runs_resume_after_outage: Literal["automatic", "manual"] = "automatic"
    # 0.7.82: a tranche job (library.tranche.execute) writes a pilot subset first and verifies
    # it before the rest. ``tranche_pilot_size``: how many items the pilot takes when the
    # decisions document marks none (taken in turn from each decision kind; 0: no pilot and no
    # gate). ``tranche_gate_max_failures``: the job stops at its gate when more pilot items than
    # this fail verification (0: any failure stops). Both are bound into a job when it is
    # created. Its writes use the planned batches (``full_auto_batch_size``).
    tranche_pilot_size: int = Field(default=40, ge=0, le=256)
    tranche_gate_max_failures: int = Field(default=0, ge=0, le=256)
    # 0.7.94: a pilot gate should stop a tranche for wrong writes, not for cover attention or
    # outages. What a tranche's pilot gate counts toward tranche_gate_max_failures.
    # "write_failures": only a write that failed or reads back wrong (a reviewed cover a retry
    # can still fix with the tags verified, an album change deferred for its cover, a file
    # changed since the review and skipped, and storage or Plex outages are listed apart);
    # "all_problems": every problem. Bound into a job when it is created (only when not the
    # default).
    tranche_gate_counts: Literal["write_failures", "all_problems"] = "write_failures"
    # 0.7.94: with stop_after_pilot, "when_clean" goes on to the rest by itself after a passing
    # gate without any attention item; "never" (default) always pauses for a reviewer's visual
    # check (pilot_review). Bound into a job when not the default.
    tranche_pilot_auto_continue: Literal["never", "when_clean"] = "never"
    # 0.7.94: a Plex outage (HTTP 503 for hours, say) should not fail a tranche at its plex
    # step. "pause_and_resume" pauses the job at the plex step (stop_reason plex_unreachable,
    # items kept) and the server resumes it once Plex answers; "fail": the step fails.
    tranche_plex_outage: Literal["pause_and_resume", "fail"] = "pause_and_resume"
    # 0.7.94: after the plex step a tranche runs the post-write audits over what it wrote
    # (spelling splits, contradicting approved copies, placeholder dates) and reports them in its
    # receipt ("report"; they never write) or skips them ("off").
    tranche_post_write_audits: Literal["report", "off"] = "report"
    # 0.7.94: rows that failed for a transient reason (an outage, say) need no retry tranche
    # built by hand. A tranche's finish step plans its rows that failed or were refused for a
    # transient reason once more ("once"; after a storage and Plex re-check, standing refusals
    # an outage explains taken in again), or leaves them for a retry tranche ("off").
    tranche_retry_round: Literal["once", "off"] = "once"
    # ---- The Plex tail of a batch, reviewed covers from the store and research beside writes --
    # A batch's Plex work has a fixed cost that is mostly idle waiting (delayed re-check sleeps
    # and an Artist-entry wait on Plex's library-wide busy flag), which a small tranche pays per
    # track. These settings remove the idle part.
    # Where a tranche job's delayed Plex re-checks run (the settle delay, the metadata rounds,
    # the poster checks): in the job's plex step, which compares every written file (posters
    # included) at least one settle delay after the batches' Plex verdict and re-syncs what
    # differs (plex_step); once after the last batch of each write (per_run); or after every
    # batch (per_batch). Full Auto outside a tranche re-checks after each batch.
    tranche_plex_rechecks: Literal["plex_step", "per_run", "per_batch"] = "plex_step"
    # How long Plex is given to put a poster or metadata back before a delayed re-check (the
    # environment variable BEATNEAT_PLEX_ARTWORK_RECHECK_DELAY_SECONDS still wins when set).
    # Counted from when the batch's Plex lanes gave their verdict.
    plex_recheck_delay_seconds: int = Field(default=45, ge=15, le=120)
    # The wait after a Plex sync refreshed Artist entries ends when Plex lists no scan activity
    # for the library any more (follow_activity), as the scan waits do; or it waits for the
    # library-wide busy flag, up to 300 s (flag).
    plex_artist_wait: Literal["follow_activity", "flag"] = "follow_activity"
    # A Plex difference one batch's sync already tried to repair and Plex kept exactly as it was
    # (an agent's artist name, "Harry Nilsson" for a file tagged "Nilsson") is not synchronized
    # again by the same batch's regroup and delayed passes; it is reported once
    # (once_per_batch), or every pass repairs it again (every_pass).
    plex_retry_kept_differences: Literal["once_per_batch", "every_pass"] = "once_per_batch"
    # A Plex sync's first pass uploads one cover per Plex album (the album's canonical cover, as
    # the later artwork stage chooses it) (once_per_album), or one per track (per_track: twelve
    # uploads for a twelve-track album).
    plex_poster_upload: Literal["once_per_album", "per_track"] = "once_per_album"
    # A cover a reviewer pinned by its exact bytes (image_url and sha256) is written from the
    # verified copy the plan stored (its larger rendition when one exists), with no new
    # discovery (store_first); or the providers are searched again first (discover_first:
    # several seconds per first-use provider pin).
    full_auto_reviewed_cover_resolution: Literal["store_first", "discover_first"] = "store_first"
    # A file whose recording (fingerprint or AcoustID recording) another copy's reviewer hold
    # already holds is skipped by forced research ("held for <group>: <reason>") unless the
    # research resolver or the evidence changed since that hold (skip_unless_new_evidence); or
    # researched again like any other file (research_again).
    research_skip_known_holds: Literal["skip_unless_new_evidence", "research_again"] = (
        "skip_unless_new_evidence"
    )
    # artwork.discover reports status "incomplete" and the sources it could not search (a
    # failure, a cooldown, the search deadline) either way; with "wait" it waits (at most 90 s)
    # for a cooling-down provider and searches once more.
    artwork_discover_cooldown: Literal["report", "wait"] = "report"
    # A research call that names files a running write holds runs on the others and reports the
    # held ones (skipped_lane_conflict) for a later call (skip_conflicting); or it is refused
    # with HTTP 409 lane_conflict (refuse).
    research_lane_conflict: Literal["skip_conflicting", "refuse"] = "skip_conflicting"
    # How many tracks Deep Research works on at once (library.deep_research and the pipeline's
    # research stage). Above 6 only with a MusicBrainz mirror (musicbrainz_mirror_url): against
    # musicbrainz.org's one request per second more lanes only queue.
    processing_lanes_deep_research: int = Field(default=6, ge=1, le=16)
    # 0.7.80: the read-only desktop's "Take over writing…" (ui/writer_takeover.py). Its default
    # "Wait until idle" asks the automation API server to drain only once no operation is in flight
    # and none finished for ``desktop_takeover_idle_seconds`` (below the fixed 30-minute idle cap);
    # then the window waits ``desktop_takeover_wait_minutes`` for the server's exit before it
    # stays read-only (the server keeps draining; "Let the server continue" cancels it).
    desktop_takeover_wait_minutes: int = Field(default=60, ge=1, le=1440)
    desktop_takeover_idle_seconds: int = Field(default=120, ge=10, le=900)
    # 0.8.20: when the window that drained this computer's automation API server
    # (Take over writing) closes, it starts that server again with the command line, folder and
    # log the server published (restart, default; automation/server_restart.py), or leaves it
    # stopped (leave). Machine-local: it starts a program on this computer.
    restart_drained_server_on_close: Literal["restart", "leave"] = "restart"
    # 0.8.62: when the window closes during a server job it started or continued: keep it running
    # on the server (keep_running) or pause it there (pause; DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE).
    server_job_on_window_close: ServerJobOnWindowClose = DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE
    # The desktop theme: Midnight (dark), Daylight (light) or Follow Windows (system: Midnight
    # while Windows uses dark mode, Daylight while it uses light mode, switched live:
    # ui/appearance.py).
    # Follow Windows is the default of a new installation; every saved settings document carries
    # its theme, so an existing choice is kept.
    theme: Literal["midnight", "light", "system"] = "system"
    startup_screen: Literal["always", "slow", "never"] = "slow"
    library_checkup: Literal["idle_changes", "never"] = "idle_changes"
    library_checkup_deep_schedule: str = Field(
        default="off", pattern=r"^(off|([01][0-9]|2[0-3]):00)$"
    )
    # 0.9.13: the main menu's form. "fit_window": names beside the pictures while the window has
    # room, the narrow menu in a small window. The button in the menu saves the same choice.
    main_menu_form: Literal["fit_window", "wide", "narrow"] = "fit_window"
    duplicates_menu_visibility: Literal["when_needed", "always"] = "when_needed"
    tools_write_pilot_first: bool = True
    # 0.8.61: what the top bar's Back and Forward step
    # through. "places": every workspace and every place opened inside one (a Settings group, a
    # part of the guide, a tool page, Library's Albums view, a Review list), as a browser does;
    # "workspaces": one entry per workspace visit, which keeps the last place shown in it.
    navigation_history_scope: Literal["places", "workspaces"] = "places"
    # Text size: one factor (0.9x to 1.2x) multiplies every type style and every row.
    font_size: Literal["small", "medium_small", "medium", "medium_large", "large"] = "medium"
    documentation_width: DocumentationWidth = "automatic"
    # Row height of every table and list (24, 28, 32 or 36 px at Medium text), multiplied by the
    # Text size factor.
    table_row_height_mode: Literal["compact", "standard", "comfortable", "spacious"] = "standard"
    reduced_motion: bool = False
    diagnostics_enabled: bool = True
    diagnostics_file_kib: int = Field(default=1024, ge=256, le=8192, strict=True)
    # 0.8.33: the built-in responsiveness monitor (ui/responsiveness_monitor.py): each time the
    # desktop window does not answer for longer than the threshold, one line with the GUI
    # thread's sampled stacks goes to responsiveness.jsonl in the Logs folder (off by default;
    # this computer's diagnostic, so machine-local).
    responsiveness_monitor_enabled: bool = False
    responsiveness_monitor_threshold_ms: int = Field(default=200, ge=100, le=5000)
    # 0.8.4 (part B): a job that ran at least 30 seconds and finishes while the desktop window is
    # not the active one is also announced as a Windows notification with its completion
    # message's title and detail; clicking it brings the window forward on the job's result
    # (long_jobs, default), or no notification is sent (off). In-window completion messages and
    # error banners are unaffected; only the desktop application reads it.
    notification_sounds: Literal["attention", "never"] = "attention"
    windows_notifications: Literal["long_jobs", "off"] = "long_jobs"
    # 0.8.5: Review's evidence drawer (the match, releases, candidates, covers and the rules that
    # decided a proposal): closed until E or a click opens it (on_demand, default), or open
    # whenever Review shows a proposal (always: the drawer's "Always show evidence"). Only the
    # desktop reads it; it never changes a proposal, a decision or a file.
    review_evidence_drawer: Literal["on_demand", "always"] = "on_demand"
    review_why_pane_start: Literal["collapsed", "expanded", "last"] = "collapsed"
    # 0.8.x (unreleased; Review hover card): what hovering a Review row shows: a short card with
    # the proposal's gist, built from the same structured why as Review's Why area (card,
    # default), the file's path and the verdict as a plain tooltip (short_text), or nothing
    # (off). Only the desktop reads it; it never changes a proposal, a decision or a file.
    review_row_hover: Literal["card", "short_text", "off"] = "card"
    review_album_mode: Literal["off", "on"] = "off"
    review_album_agreement: AlbumAgreement = "more_than_half"
    # 0.8.58 (Review option D): what K does in Review: Keep as is (keep, default: Approve, Keep
    # as is and Skip are A, K and S; P moves to the previous proposal) or the previous proposal,
    # as before 0.8.58 (previous). Only the desktop reads it; a key never writes a file.
    review_k_key: Literal["keep", "previous"] = "keep"
    # 0.8.58 (Review option D): the state Review opens on: To decide (decide, default: the
    # proposals that wait for a decision) or every state (all). Only the desktop reads it; it
    # never changes a proposal, a decision or a file.
    review_start_state: Literal["decide", "all"] = "decide"
    # 0.8.37 (part LE): after a change in Review whose files' rows were read again and patched
    # in, the whole queue is read again once no further change came for this many seconds (it
    # was a fixed 30 s since 0.8.36). Shorter shows what a change touched beyond its own files
    # sooner; longer reads a large queue (minutes at 200,000 rows) less often during busy work.
    # Only the desktop reads it; it never changes a proposal, a decision or a file.
    review_queue_reread_seconds: int = Field(default=30, ge=5, le=600)
    # The Assistant side panel (desktop only; application/assistant_tools): an AI model the user
    # chose answers questions about the Library. Its authority is read + propose: it reads through
    # an allow-list of read-only operations and offers Deep Research of exact tracks, which only
    # the user's click starts; it never writes files, tags, Plex or settings. Nothing is sent until
    # a provider is chosen and its privacy choice confirmed once (interface state, not a setting).
    # Keys live only in the Windows Credential Manager (keyring:beatneat/assistant-<provider>).
    # Whether the window shows the Assistant (its top-bar button and Ctrl+Shift+A).
    assistant_enabled: bool = True
    # Who answers: nobody until the user chooses (none), Claude through the Anthropic Messages
    # API, any OpenAI-compatible endpoint, or a model on this computer through Ollama.
    assistant_provider: Literal[
        "none", "claude", "openai_compatible", "ollama", "openai", "xai", "gemini", "lm_studio"
    ] = "none"
    # The Claude model (Sonnet 5.5 by default; Opus 5.5 most capable, Haiku 5.5 fastest).
    assistant_claude_model: Literal["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"] = (
        "claude-sonnet-5-5"
    )
    # The OpenAI-compatible endpoint's or Ollama's model name, and the endpoint's base URL
    # (https://, or http:// on this computer; empty with Ollama: http://127.0.0.1:11434).
    # Machine-local.
    assistant_model: str = Field(default="", max_length=128)
    assistant_endpoint_url: str = Field(default="", max_length=300)
    # What the Assistant may send: tag values (titles, artists, albums and the other tags; folder
    # paths and file names hidden, tracks named by references) or tag values and folder paths.
    assistant_privacy: Literal["tags", "tags_and_paths"] = "tags"
    assistant_send_full_folder_paths: bool = False
    # ---- AI evidence (0.8.37 part AI; both off by default) ----
    # Evidence only: an answer feeds Review's Why area and the confidence model, never a write
    # (application/ai_evidence). Claude uses the Assistant's stored key
    # (keyring:beatneat/assistant-claude); Ollama runs on this computer.
    # The AI research report for hard tracks (library.ai_research_report.run): nobody (off),
    # Claude with web search, or a model on this computer through Ollama (no web access).
    ai_research_report_provider: Literal[
        "off", "claude", "ollama", "openai", "xai", "lm_studio", "openai_compatible", "gemini"
    ] = "off"
    ai_research_report_model: str = Field(default="", max_length=128)
    # The Claude model of the report (Sonnet 5.5 by default; Opus 5.5 most
    # capable, Haiku 5.5 cheapest).
    ai_research_report_claude_model: Literal[
        "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"
    ] = "claude-sonnet-5-5"
    # The Ollama model of the report (such as qwen3:30b-a3b). Machine-local.
    ai_research_report_ollama_model: str = Field(default="", max_length=128)
    # What the report sends: tag values, the length and research's proposals and evidence
    # (tags), or also the file name and its two parent folder names (tags_and_names); never a
    # drive, a share or a full path.
    ai_research_report_sends: Literal["tags", "tags_and_names"] = "tags"
    # The most web searches one track's report may run (Claude; $10 per 1,000 searches).
    ai_research_report_searches_per_track: int = Field(default=5, ge=1, le=10)
    # The report's caps in US dollars: per track (a track starts only while the run's and the
    # month's remaining budgets each cover it), per run and per calendar month (UTC).
    ai_research_report_track_budget_usd: float = Field(default=0.50, ge=0.01, le=10.0)
    ai_research_report_run_budget_usd: float = Field(default=5.0, ge=0.0, le=1000.0)
    # None leaves the independent caps alone. Zero blocks every paid request in scope.
    ai_evidence_monthly_ceiling_usd: float | None = Field(
        default=None, ge=0, le=10_000, multiple_of=0.01, strict=True, allow_inf_nan=False
    )
    ai_research_report_monthly_budget_usd: float = Field(default=20.0, ge=0.0, le=5000.0)
    # Cover image reading (library.cover_reading.run): nobody (off), a vision model on this
    # computer through Ollama, or Claude.
    ai_cover_reading_provider: Literal[
        "off", "ollama", "claude", "openai", "xai", "gemini", "lm_studio", "openai_compatible"
    ] = "off"
    ai_cover_reading_model: str = Field(default="", max_length=128)
    # The Claude model that reads covers (Sonnet 5.5 by default).
    ai_cover_reading_claude_model: Literal[
        "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"
    ] = "claude-sonnet-5-5"
    # The Ollama vision model (such as gemma4:26b). Machine-local.
    ai_cover_reading_ollama_model: str = Field(default="", max_length=128)
    # The cover reading's caps in US dollars: per picture, per run and per calendar month.
    ai_cover_reading_image_budget_usd: float = Field(default=0.05, ge=0.001, le=1.0)
    ai_cover_reading_run_budget_usd: float = Field(default=2.0, ge=0.0, le=500.0)
    ai_cover_reading_monthly_budget_usd: float = Field(default=5.0, ge=0.0, le=1000.0)
    # Ollama's address for both features (empty: http://127.0.0.1:11434; https:// anywhere or
    # http:// on this computer). Machine-local.
    ai_evidence_ollama_url: str = Field(default="", max_length=300)
    ai_evidence_lm_studio_url: str = Field(default="", max_length=300)
    ai_evidence_custom_input_price_usd: float | None = Field(default=None, ge=0, le=10_000)
    ai_evidence_custom_output_price_usd: float | None = Field(default=None, ge=0, le=10_000)
    ai_evidence_custom_free: bool = False
    # Whether research's hard-track evidence includes the stored AI answers of a track (on;
    # reads the database only, sends nothing), or leaves them to Review's Why area (off).
    ai_evidence_in_research: Literal["on", "off"] = "on"
    # Which tracks a run asks about when it names none: the hard tracks waiting in Review
    # with a lead under research_hard_track_threshold (in_review), or also every researched
    # track research proposed nothing for (in_review_and_unresolved).
    ai_evidence_tracks: Literal["in_review", "in_review_and_unresolved"] = "in_review"
    # 0.7.72: when BeatNeat checks GitHub for a newer release on its own, so the check runs
    # on a schedule and not only when clicked (the desktop and the automation API server;
    # application/update_schedule.py). "on_request": only the explicit check; "startup": once at
    # each start; "daily" (default): at start when the last completed check is older than 24
    # hours, then every 24 hours while running; "weekly": the same with seven days. Its own
    # consent: Network privacy (online_lookup_enabled) governs music-provider lookups, not this
    # check.
    update_check_schedule: Literal["on_request", "startup", "daily", "weekly"] = "daily"
    installer_download_retention_days: int = Field(
        default=DEFAULT_DOWNLOAD_RETENTION_DAYS, ge=1, le=MAX_DOWNLOAD_RETENTION_DAYS
    )
    # 0.7.72: which releases a check reports. "prerelease" (default: every release of this
    # project is published as a GitHub pre-release): the newest release by version, a
    # pre-release notify-only; "final": only final releases (GitHub's /releases/latest).
    # An installer is offered only for an immutable, final, digest-bound, attested release.
    update_check_releases: Literal["prerelease", "final"] = "prerelease"
    # 0.7.72: an anonymous update check sees no release of a private repository (a private fork,
    # for example). An optional GitHub token (fine-grained, read-only, that repository only)
    # behind this keyring reference (keyring:beatneat/github; the token lives in the Windows
    # Credential Manager) is sent by every update check to api.github.com only. Machine-local:
    # never in a settings profile.
    github_credential_ref: str | None = None
    # 0.7.95: the SQLite library every connection uses (db/sqlite_library), kept up to date.
    # "bundled" (default): the pysqlite3 package with a current SQLite (pysqlite3 0.6.2 bundles
    # SQLite 3.54.1), kept current by sqlite_auto_update; "python": CPython's own sqlite3
    # (3.49.1 in Python 3.12.10), also the automatic fallback when the bundled library fails to
    # import or its self-test. Read once at start (written beside the database as
    # sqlite-library.json), so a change applies after a restart; the database file needs no
    # migration either way. Machine-local.
    sqlite_library: Literal["bundled", "python"] = "bundled"
    # 0.7.95: SQLite releases are checked like BeatNeat releases (paced by
    # update_check_schedule; application/sqlite_updates.py). "automatic" (default): a newer
    # bundled package is downloaded (PyPI, size and SHA-256 checked), self-tested and installed
    # beside the database while no write runs, and runs from the next start; "notify": checked
    # and announced only; "off": never checked. An installer build only announces.
    sqlite_auto_update: Literal["automatic", "notify", "off"] = "automatic"
    # 0.8.x (unreleased; part Z, migration 0091): lossless compression of the large stored
    # documents (the file and artwork transaction journals, provider results and cache,
    # fingerprints, the review and artwork execution snapshots; db/compressed_text) and each
    # fingerprint stored once (in its fingerprints row). "on" (default): new writes are stored
    # compressed and once; "off": new writes stay plain text on the row. Reads never depend on it:
    # every stored value reads back exactly as written, whichever way it was stored, and
    # maintenance.database.compress.* converts existing rows.
    database_compression: Literal["on", "off"] = "on"
    # 0.7.95: the rules cannot be configured to conflict. A settings change that leaves rules
    # without a winner (a preferred-spelling cycle, one variant given two preferred spellings)
    # is refused (refuse_unresolvable); conflicts the precedence decides are listed with the
    # change and in settings.conflicts either way. warn_only saves such a change and lists it.
    rule_conflict_updates: Literal["refuse_unresolvable", "warn_only"] = "refuse_unresolvable"
    # 0.7.95: when two rules disagree on a track, research and the spelling audits
    # follow the precedence and record rule_conflict evidence (both rules and the winner) shown in
    # Review (record), or follow the precedence silently (off).
    rule_conflict_evidence: Literal["record", "off"] = "record"
    # ---- Non-music content, clearing fields in values rows, short clips' fingerprints,
    # representative-cover keywords and Plex regrouping after tag writes ----
    # Rule (cn): non-music content (comedy clips, sound bites, commercials, station carts, TV
    # themes, test signals, sound effects, personal recordings) is classified from folder and
    # file names, durations, genres and release types (names_only), plus the decoded audio's
    # speech share and test-signal shape (names_and_signal, default); off classifies nothing.
    # library.content_classes.audit and .groupings are read-only (application/content_classes).
    content_class_detection: Literal["names_and_signal", "names_only", "off"] = "names_and_signal"
    # Rule (co): the grouping shape. by_source_size (default): a source (show, film, comedian,
    # brand, station) with content_grouping_min_clips distinct clips or more gets its own album
    # "<Source> - Clips" (Radio Bits, Commercials), artist and album artist the source; smaller
    # sources share their class's album (Comedy, Sound Bites, TV Themes) under Various Artists,
    # the source as the track artist. shared_albums: every clip on its class's shared album;
    # own_album_per_source: every source its own album.
    content_grouping_shape: Literal["by_source_size", "shared_albums", "own_album_per_source"] = (
        "by_source_size"
    )
    content_grouping_min_clips: int = Field(default=3, ge=2, le=50)
    # Rule (cp): a single-source grouping takes the year its source first appeared (The
    # Simpsons 1989, Caddyshack 1980) and a mixed grouping (Comedy, Sound Bites, Test Tones) no
    # date, a stale date cleared (source_first_year); no grouping carries a date (no_date); or
    # each file keeps its own date (keep_file_dates).
    content_grouping_date: Literal["source_first_year", "no_date", "keep_file_dates"] = (
        "source_first_year"
    )
    # Rule (cq): the comedy genre is "Comedy" (comedy, default) or "Comedy Performance"
    # (comedy_performance).
    content_comedy_genre: Literal["comedy", "comedy_performance"] = "comedy"
    # Rule (cr): a sound bite whose source cannot be identified takes the artist "[unknown]"
    # inside Sound Bites (unknown, default), "Various Artists" (various_artists), or waits for
    # Review (hold).
    content_unidentified_artist: Literal["unknown", "various_artists", "hold"] = "unknown"
    # Rule (cs): a sound-effects release MusicBrainz credits to "[no artist]" takes a readable
    # artist: its series, else its label (label_or_series, default: LaserLight Digital,
    # Halloween Sound Effects); or keeps "[no artist]" (no_artist).
    content_no_artist_credit: Literal["label_or_series", "no_artist"] = "label_or_series"
    # Rule (ct): personal recordings (home recordings, answering-machine messages, voice memos)
    # go to the private grouping "Personal Recordings" (genre Personal, no date, neutral titles,
    # no names) and are kept out of research and provider lookups (private_grouping, default);
    # are kept out of research and wait for Review (hold); or are not detected (off).
    content_personal_recordings: Literal["private_grouping", "hold", "off"] = "private_grouping"
    # 0.8.x (unreleased; part Y): the personal words of a name ("family", "my son", "my
    # daughter", "home recordings", "voicemail from"...) mark a file as a personal recording only
    # when it has no readable artist and no album (untagged_only, default: the voice-recorder
    # name rule's test; "Family Affair" by Sly & the Family Stone is music), wherever they
    # appear (always: 0.7.96's rule), or never (off). Folders, the private grouping's own tags
    # and voice-recorder names still mark a file under every choice.
    content_personal_name_words: Literal["untagged_only", "always", "off"] = "untagged_only"
    # Rule (cu): a film or TV clip is credited to the show or film ("Caddyshack", not "Bill
    # Murray"; show_or_film, default) or to the performer the file names (performer).
    content_clip_credit: Literal["show_or_film", "performer"] = "show_or_film"
    # Local speech recognition for untitled speech clips (application/content_speech): off
    # (default), or faster-whisper when it is already installed in this Python and its model is
    # already in the local cache (local_whisper; never downloads anything). Machine-local.
    content_speech_recognition: Literal["off", "local_whisper"] = "off"
    commercial_recognition: Literal["off", "on"] = "off"
    commercial_recognition_invoice_microunits: int | None = Field(
        default=None, ge=1, le=1_000_000_000_000, strict=True
    )
    commercial_recognition_spending_limit_microunits: int = Field(
        default=0, ge=0, le=1_000_000_000_000, strict=True
    )
    content_speech_model: str = Field(default="large-v3", min_length=1, max_length=200)
    # 0.7.97: the speech add-on (pyproject extra "speech", faster-whisper) runs on this
    # computer's CPU with 8-bit weights by default (cpu, int8), on an NVIDIA GPU (cuda) or
    # wherever CTranslate2 finds one (auto); its CPU threads (0 = the library's default); and
    # whether a model not yet in the local cache may be downloaded from the Hugging Face hub at
    # run time (never, default; allow). Machine-local.
    content_speech_device: Literal["cpu", "cuda", "auto"] = "cpu"
    content_speech_compute_type: Literal[
        "int8", "int8_float16", "float16", "float32", "default"
    ] = "int8"
    content_speech_cpu_threads: int = Field(default=0, ge=0, le=64)
    content_speech_model_download: Literal["never", "allow"] = "never"
    # A values row (a reviewer's or a tranche decision) may clear a field it names in "clear"
    # (a stale date on a no-date grouping), journaled with the before-state and undone like any
    # other write (allow, default); or values rows can only set fields (refuse).
    reviewer_values_clear: Literal["allow", "refuse"] = "allow"
    # A clip shorter than 30 s is matched by containment: it is the same recording when it lies
    # inside a longer copy over at least 80 % of its length (a 20 s TV clip of a song inside the
    # 40 s album track; contain, default); or short clips are not compared (off).
    fingerprint_short_clip_containment: Literal["contain", "off"] = "contain"
    # A clip shorter than 3 s, which Chromaprint cannot fingerprint, is recorded as too_short
    # (no fingerprint gate on its writes; a 0.5 s test-tone chirp, say), or as a failed
    # fingerprint (failed).
    fingerprint_too_short: Literal["too_short", "failed"] = "too_short"
    # Representative covers: "Source = keywords" pairs the keyword-image search uses instead of
    # the title's literal words ("Budweiser = Budweiser neon sign; Caddyshack = golf course").
    representative_cover_keyword_overrides: str = ""
    # Representative covers: when a provider's artist search finds several acts of one name
    # (Deezer's "South Park": a rap duo, a country band), only the act whose releases or
    # MusicBrainz identity match is used, and a show, film or brand never takes a same-named
    # music act's covers (disambiguate, default); or the first match (first_match).
    representative_cover_same_name_acts: Literal["disambiguate", "first_match"] = "disambiguate"
    # Plex regrouping after tag writes: when a written track's Plex album container disagrees
    # with its tags after plex.check.resync or a tranche's Plex step, it is moved into the album
    # its tags name (one-track containers merged into it; regroup, default), only reported
    # (report), or neither (off).
    plex_regroup_after_write: Literal["regroup", "report", "off"] = "regroup"
    # When the album the tags name has no Plex container yet: a targeted scan of the folder and
    # a refresh of its tracks let Plex create it (targeted_scan, default), or it is only
    # reported (report). Either way the report names the folder round trip (rename the folder,
    # let Plex scan it, rename it back) as the manual step; BeatNeat never renames folders.
    plex_regroup_missing_album: Literal["targeted_scan", "report"] = "targeted_scan"
    # Which containers a regroup merges: only those whose tracks share a folder with the
    # album's other tracks (same_folder, default: the same-folder rule), or any whose tags name
    # the album (tags_agree).
    plex_regroup_scope: Literal["same_folder", "tags_agree"] = "same_folder"
    # A track whose tags Plex did not take (no track artist and no date in Plex while the file
    # has both, or a container whose artist is neither of the tags' artists, titled after
    # another act's album) is moved on its own to the album its tags name (move_tracks, default:
    # a container holding two albums is split, never renamed or merged), or only reported
    # (report).
    plex_regroup_ignored_tags: Literal["move_tracks", "report"] = "move_tracks"
    # After any Plex scan (whoever started it), the API server checks the tracks Plex created
    # since the last sweep and repairs the misfiled ones (automatic, default: a re-sync, then
    # the regroup; only while plex_sync_mode is automatic), lists them (report), or does
    # nothing (off). A later Plex scan can misfile written tracks under an unrelated artist
    # that no tool step would check again.
    plex_post_scan_sweep: Literal["automatic", "report", "off"] = "automatic"
    # After library.stale_frames.rewrite (the batch rewrite of written albums' stale (cl)
    # frames) and its Plex refresh, the same-folder album splits that remain are listed for a
    # confirmation of plex.album_duplicates.consolidate (confirm), or consolidated at once when
    # the check confirmed them (after_verify, default: the most efficient choice, still limited
    # to same-folder splits).
    stale_frames_rewrite_consolidate: Literal["confirm", "after_verify"] = "after_verify"
    # ---- The write path and accuracy ----
    # A reviewer's own value (review.approve_values, a tranche values row) is written as given:
    # no Library spelling, album convergence or billing replaces it (write_as_given, default:
    # an approved "The Go-Go's" is not written "Go-Go's"); or it converges like a research value
    # and the item records value_substituted with the rule (record_substitution).
    manual_value_convergence: Literal["write_as_given", "record_substitution"] = "write_as_given"
    # Which of an album's other copies an approval's album artist converges to: only copies of
    # the same act (the same spelling, or a related name tied by the same release group or the
    # same MusicBrainz artist; same_act, default), or any related name on an album of the same
    # title (album_title, which can turn MC Hammer into 'hammer' or Brandy and Monica into
    # Brandy).
    album_artist_convergence_scope: Literal["same_act", "album_title"] = "same_act"
    # Which spelling of that act is written: the preferred-spelling order (your own pick, the
    # preferred spelling, the release's billing, the recorded Plex name; nothing
    # converges without one of them; owner_order, default), or the spelling most copies use
    # (library_majority; your own pick for an artist still comes first).
    album_artist_convergence_spelling: Literal["owner_order", "library_majority"] = "owner_order"
    # A write that changes only the (cl) frames (a tranche frames_only row, Full Auto on a
    # frames-only approval) keeps its verified backup whatever backup_strategy says, so
    # review.undo restores it by its metadata operation id (retain, default); or the backup
    # follows backup_strategy (database_history can restore from saved tags).
    frames_only_backup: Literal["retain", "backup_strategy"] = "retain"
    # Rule (dh): a song title repeated inside one album or show gets "(2)", "(3)" on its later
    # copies so every file gets the standard "{artist} - {title}" name (numbered, default; Saint
    # Stephen twice at Cornell 1977, "Jam" five times); or repeated titles keep their tags and
    # the rename is skipped (off).
    title_repeat_suffix: Literal["numbered", "off"] = "numbered"
    # Files of a tranche never integrity-audited or fingerprinted are checked during its freeze
    # (run_missing, default) instead of being refused at write time (refuse).
    tranche_source_checks: Literal["run_missing", "refuse"] = "run_missing"
    # When fpcalc stops at a corrupt frame or returns a short fingerprint, the fingerprint is
    # computed from ffmpeg's error-tolerant decode (decode_on_failure, default), or the raw
    # file's result stands (raw_only).
    fingerprint_decode_fallback: Literal["decode_on_failure", "raw_only"] = "decode_on_failure"
    # 0.8.x (unreleased; part Y): a file whose fingerprint failed under an older fingerprint
    # engine (FINGERPRINT_ENGINE_VERSION, recorded with every attempt since migration 0090; none
    # recorded reads as older) is fingerprinted again once on the current engine: by
    # library.fingerprint.missing, and by library.identify, library.deep_research and
    # library.process before they give up (automatic, default); only when asked: Library
    # health's Retry or library.fingerprint.missing with retry_outdated (ask); or never (off).
    # A failure on the current engine is never retried by this rule.
    fingerprint_retry_outdated_failures: Literal["automatic", "ask", "off"] = "automatic"
    # A tranche receipt's needs_good_copy block lists each damaged source with its fingerprint
    # twins and same-recording copies ranked by audio quality (with_candidates, default), or the
    # damaged files only (list_only).
    tranche_damaged_source_report: Literal["with_candidates", "list_only"] = "with_candidates"
    # A decision that names an exact spelling differing only in display (case, an apostrophe, an
    # ellipsis) is written (when_decided, default), or such a change is treated as no change and
    # reported (never).
    write_display_only_spelling: Literal["when_decided", "never"] = "when_decided"
    # A tranche write whose standardized file name is taken is classified with the duplicate
    # model: the same audio becomes a follow-up duplicates preview, other audio is reported with
    # a numbered name (report_duplicates, default); or attention only (attention_only).
    # Keep the two original values for saved profiles. The explicit choices apply to
    # desktop and automation previews alike, including filename-only changes.
    tranche_filename_collisions: Literal[
        "report_duplicates", "attention_only", "skip", "number", "compare", "ask"
    ] = "report_duplicates"
    # A second approval of one file within this many seconds of the first is flagged
    # (approval_conflict); the later one is the approval.
    approval_conflict_seconds: int = Field(default=5, ge=1, le=60)
    # The date rules ignore a film's premiere date as a soundtrack album's release date (ignore,
    # default; Pretty in Pink premiered 1986-01-29, its soundtrack came out 1986-02-28), or
    # accept it (allow).
    album_date_film_premiere: Literal["ignore", "allow"] = "ignore"
    # Two fingerprints are compared in 15-second windows aligned at their best offsets, telling
    # another mix of the same take, another recording and an edit apart (on, default), or by the
    # whole-file bit error only (off).
    fingerprint_window_compare: Literal["on", "off"] = "on"
    # A stereo copy of a song whose original release predates stereo is a re-recording: held
    # for review (hold, default), noted only (report), or not checked (off).
    stereo_rerecording_signal: Literal["hold", "report", "off"] = "hold"
    # The first year a release can be in stereo for the check above.
    stereo_era_first_year: int = Field(default=1958, ge=1955, le=1970)
    # -- Plex regroup verification, album consolidation, MPEG Layer II files, agent matches --
    # A regroup's verification (plex.regroup.execute, the resync's and a tranche's regroup) asks
    # plex.check up to plex_regroup_verify_attempts times, waiting for Plex's activity to end and
    # then plex_regroup_verify_delay_seconds between attempts, before it journals UNVERIFIED
    # (Plex can take minutes to show a merged album as one album).
    plex_regroup_verify_attempts: int = Field(default=4, ge=1, le=10)
    plex_regroup_verify_delay_seconds: int = Field(default=30, ge=0, le=300)
    # A duplicate-album group whose containers sit in several folders (two containers in one
    # artist's folder of the album and one in another artist's, for example):
    # plex.album_duplicates.consolidate merges the containers of each folder with each other and
    # leaves the containers of other folders for the duplicates pass (same_folder_parts, default:
    # the same-folder rule), or decides and merges the whole group as one (whole_group).
    plex_album_consolidation_mixed_groups: Literal["same_folder_parts", "whole_group"] = (
        "same_folder_parts"
    )
    # 0.8.x (unreleased; part Y9): after a batched write's Plex re-sync,
    # one folder whose tracks Plex put in two or more album containers of one artist and title
    # (with agreeing tags) is merged through plex.album_duplicates.consolidate (scope
    # same_folder: journaled, verified, never across folders, never a group the audit keeps
    # separate; automatic, default), listed in the run's result and on Home (ask), or left
    # (off). Plex has no automatic Undo for a merge; plays, ratings and playlists are kept.
    plex_merge_split_albums_after_writes: Literal["automatic", "ask", "off"] = "automatic"
    # Rule (dj): MPEG Layer II audio under an .mp3 name is converted to a real MPEG-1 Layer III
    # file (convert_to_mp3, default: decoded with ffmpeg and encoded with libmp3lame, the tags
    # and the cover carried over, the length (50 ms) and the decoding verified, the original
    # kept in managed recovery, journaled and undoable; renamed to .mp2 when it cannot be
    # converted), renamed to .mp2 (rename_to_mp2) or only listed (report).
    mp2_in_mp3_container: Literal["convert_to_mp3", "rename_to_mp2", "report"] = "convert_to_mp3"
    # 0.8.x (unreleased): a file whose bytes are another container
    # than its extension names (MP4/AAC under an .mp3 name) is renamed to its content's
    # extension in the same folder (library.content_mismatch.rename; rename), and writers that
    # refuse it name that tool and Full Auto renames it before writing it; or nothing renames
    # such a file (leave). MPEG Layer II audio is mp2_in_mp3_container's (ruling dj).
    content_mismatch_files: Literal["rename", "leave"] = "rename"
    # That conversion's Layer III bitrate: CBR 320 kbps (cbr_320, default: at least every Layer II
    # bitrate up to 320 kbps and the most Layer III holds, so a second lossy generation loses the
    # least), the smallest standard Layer III bitrate at least the source's (match_source), or
    # LAME's highest-quality VBR (vbr_v0, about 245 kbps on average).
    mp2_conversion_bitrate: Literal["cbr_320", "match_source", "vbr_v0"] = "cbr_320"
    # Plex agent matches of same-named acts (two bands share a name and Plex matches the
    # artist to the other one): plex.artists.agent_mismatch.audit compares an artist's agent
    # match (the MusicBrainz id Plex lists for it) with the MusicBrainz artist ids its files
    # carry (musicbrainz_ids, default), or is off.
    plex_agent_mismatch_detection: Literal["musicbrainz_ids", "off"] = "musicbrainz_ids"
    # The fix (plex.artists.agent_mismatch.execute, after a preview's confirmation): match the
    # artist to the agent entry Plex lists whose MusicBrainz id is the files', else unmatch it
    # (match_or_unmatch, default); always unmatch (unmatch); or report only (report).
    plex_agent_mismatch_fix: Literal["match_or_unmatch", "unmatch", "report"] = "match_or_unmatch"
    # How many of an artist's files must carry the same MusicBrainz artist id (and none of them
    # the agent's) before the agent match counts as a mismatch.
    plex_agent_mismatch_min_files: int = Field(default=2, ge=1, le=50)
    # -- Plex agent-match review, unsupported and empty audio, manifests, replacement copies
    # and Plex health --
    # A reviewer's guids choice (plex.artists.agent_mismatch.preview) overrides any verdict
    # (with_confirmation, default: match_confirmed, mixed, files_unknown, agent_ids_unknown; the
    # confirmation id binds the override), or applies to a mismatch only (mismatch_only).
    # Example: two bands share a name, and a few files of one carry the other's MusicBrainz id,
    # so the audit calls the match confirmed while the reviewer knows it is wrong.
    plex_agent_match_reviewer_override: Literal["with_confirmation", "mismatch_only"] = (
        "with_confirmation"
    )
    # The Fix Match candidates are weighed against the files: the name against the artist's
    # title and folders, the MusicBrainz disambiguation and areas against the folders and tags,
    # the active years against the years the files name (weigh, default: a pick of another name
    # is refused; a targeted audit reports identity_doubt), or not (off).
    plex_agent_match_identity_check: Literal["weigh", "off"] = "weigh"
    # Files whose MusicBrainz artist id contradicts the chosen match are listed with the
    # rewrite that corrects them (offer_rewrite, default:
    # plex.artists.agent_mismatch.file_ids.preview), only listed (flag_only), or not read
    # (off).
    plex_agent_match_file_ids: Literal["offer_rewrite", "flag_only", "off"] = "offer_rewrite"
    # A library scan lists the audio files BeatNeat does not read (Shorten .shn, WAV stubs,
    # True Audio .tta, disc images .iso ...) with their size and whether they are empty
    # (list, default: library.unsupported_audio.list), or skips them silently (skip). Example:
    # a failed copy leaves empty .shn and .wav files that no scan inventories; this lists them.
    scan_unsupported_audio: Literal["list", "skip"] = "list"
    # A 0-byte Library file of any extension gets its zero_length integrity finding (fail) when a
    # scan sees it, so review.damaged_sources lists it as lost audio at once, also when the scan
    # could not read it (at_scan, default), or only when the integrity audit runs (on_audit).
    # Without it, empty files sit as inventory errors that nothing presents.
    zero_length_audio_report: Literal["at_scan", "on_audit"] = "at_scan"
    # review.damaged_sources names the container each listed file's bytes hold (read_container,
    # default: RIFF/WAVE under an .mp3 name, for example), or not (off).
    damaged_source_container: Literal["read_container", "off"] = "read_container"
    # library.manifest.export can record the decoded audio's MD5 for a lossless file (default),
    # or size and SHA-256 only (off).
    library_manifest_decoded_md5: Literal["lossless", "off"] = "lossless"
    # The files a manifest lists: every file below the Library roots (all_files, default: info
    # .txt, .md5/.ffp lists and covers too), or the audio files only (audio_only).
    library_manifest_scope: Literal["all_files", "audio_only"] = "all_files"
    # 0.8.37 part QX: the scheduled Library manifest check
    # (library.manifest.check), which catches 0-byte copy loss before it reaches the backups:
    # weekly (default), daily or off; the day of a weekly check (sunday by default) and the local
    # time it starts (03:00 by default: at night, while nobody plays music). The API server runs
    # it as an operation run (Pause, Stop and Continue).
    library_manifest_check_schedule: Literal["weekly", "daily", "off"] = "weekly"
    library_manifest_check_day: Literal[
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
    ] = "sunday"
    library_manifest_check_time: str = Field(
        default="03:00", pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
    )
    # A scheduled check the computer missed (the server was not running): wait for the next
    # scheduled time (next_time, default: the check never starts in the day while music plays),
    # or run it soon after the server starts (after_start).
    library_manifest_check_missed: Literal["next_clock", "next_time", "after_start"] = "next_clock"
    # What the check reads: each new or changed file's SHA-256 (hashes, default; the earlier
    # manifest's entries of unchanged files are reused, so after the first check only new and
    # changed files are read), or sizes and modification times only (sizes: fast, still catches
    # emptied and missing files).
    library_manifest_check_depth: Literal["hashes", "sizes"] = "hashes"
    # The API server prepares proposals from these machine-local folders. No folders means idle.
    trusted_tag_folders: list[str] = Field(default_factory=list, max_length=64)
    intake_folders: list[str] = Field(default_factory=list, max_length=32)
    intake_playlist: str = ""
    intake_playlist_programs: list[str] = Field(default_factory=list)
    intake_playlist_folder: str = ""
    intake_check_schedule: Literal[
        "every_15_minutes",
        "every_30_minutes",
        "hourly",
        "every_2_hours",
        "every_6_hours",
        "every_12_hours",
        "daily",
        "at_start",
        "off",
    ] = "every_15_minutes"
    intake_run_songs: Literal[25, 50, 100, 250] = 250
    intake_daily_limit: Literal[250, 500, 1000, 5000] = 1000
    intake_settle_minutes: Literal[2, 5, 10, 30] = 5
    intake_source_retry_days: Literal[1, 3, 7] = 3
    intake_playlist_wait_hours: Literal[6, 24, 72] = 24
    intake_remove_empty: bool = True
    intake_pause_full_screen: bool = True
    intake_check_time: str = Field(default="03:00", pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    intake_full_auto: bool = False
    # 0.8.37 part QX: Compare with backup copies (library.backup_compare.audit). How a library
    # file is matched with its mirror copy at the same relative path: by size (sizes, default),
    # or by size and SHA-256 (hashes: reads both copies of every same-size pair).
    backup_compare_depth: Literal["sizes", "hashes"] = "sizes"
    # Machine-local: the folders that mirror each Library root for the comparison,
    # "<library root>=<mirror folder>" per line; empty (default): the genre repair's mirror
    # folders (genre_restore_mirror_roots) are compared.
    backup_compare_mirror_roots: list[str] = Field(default_factory=list, max_length=8)
    # library.duplicates.remove.batches (preview and execute) while Plex does not answer: say
    # "Plex unavailable" at the top and pause the run until Plex answers, as a tranche does
    # (pause_and_resume, default), or refuse every group playlists_unreadable (refuse).
    duplicates_plex_outage: Literal["pause_and_resume", "refuse"] = "pause_and_resume"
    # A file whose title tag carries the " (N)" its name carries is a numbered title (rule (dh),
    # title_repeat_suffix: "Saint Stephen (2)"), not a copy: such files of one album stay apart
    # unless their audio is identical (distinct_performances, default), or " (N)" is always a
    # copy marker (copy_marker).
    duplicate_copies_numbered_titles: Literal["distinct_performances", "copy_marker"] = (
        "distinct_performances"
    )
    # Where a tranche receipt's needs_good_copy looks for a replacement of a damaged source:
    # the Library, the managed recovery folder and the recycle bins (library_recovery_and_recycle,
    # default: a clean copy may sit in a share's recycle bin, such as
    # M:\@Recycle\BeatNeat Recovery; 0.8.37: also Samba's .recycle and Windows'
    # $RECYCLE.BIN), the Library and managed recovery (library_and_recovery), or the Library
    # only (library_only).
    replacement_copy_search: Literal[
        "library_recovery_and_recycle", "library_and_recovery", "library_only"
    ] = "library_recovery_and_recycle"
    # Plex's own database folder ("Plug-in Support\Databases") as this computer reaches it (a
    # share or a mapped drive); None: not checked. Machine-local.
    plex_database_folder: str | None = None
    # Whether system.status and plex.status report Plex's scheduled database backups (failed
    # "-tmp" or empty backups, the last good one's age) when plex_database_folder is reachable
    # (when_reachable, default) or not (off).
    plex_database_backup_check: Literal["when_reachable", "off"] = "when_reachable"
    # How old the newest good Plex database backup may be before it is reported (Plex backs up
    # every three days by default).
    plex_database_backup_max_age_days: int = Field(default=7, ge=1, le=90)
    # How long Plex must answer 503 (or not answer) before system.status reports a long outage.
    plex_outage_alert_minutes: int = Field(default=30, ge=1, le=1440)
    # How often system.status asks Plex whether it answers, in the background (minutes; 0: only
    # what other operations saw).
    plex_health_check_minutes: int = Field(default=5, ge=0, le=120)
    # -- Same-name acts, dateless album frames, the mirror fallback, joint-credit ids and
    # user-data restores --
    # Same-name acts in one Plex artist (two bands share a name; one Plex artist holds the
    # tracks of both, and a file of one band carries its own act's id): each file whose
    # MusicBrainz artist id contradicts the chosen agent match is weighed on its own, and only
    # files the chosen match fits better are offered for the id rewrite; a file its own id fits
    # better is reported distinct_act_same_name (keep_apart, default), or every contradicting
    # file is offered (rewrite_all).
    plex_agent_match_same_name_acts: Literal["keep_apart", "rewrite_all"] = "keep_apart"
    # That weighing also compares each act's catalog (the titles of its release groups and
    # recordings, one cached MusicBrainz browse each) with the file's title and album (compare,
    # default), or uses the acts' profiles only (off).
    plex_agent_match_catalog_titles: Literal["compare", "off"] = "compare"
    # An album write to a file without a date clears the compilation flag and a Various Artists
    # album-artist sort as rule (cl), album_write_original_frames, says and leaves its
    # original-date frames as they are (clear_compilation_frames, default: otherwise the
    # stale-frames rewrite skips such a file with no_album_frame_plan on every run), or makes no
    # frame plan without a date (skip).
    album_frames_without_date: Literal["clear_compilation_frames", "skip"] = (
        "clear_compilation_frames"
    )
    # When the MusicBrainz mirror (musicbrainz_mirror_url) does not answer (a transport failure,
    # its shared cooldown, HTTP 500/502/503/504): ask musicbrainz.org instead at its own one
    # request per second with the project's User-Agent (public_rate_limited, default: a hung
    # mirror then does not fail every lookup), wait for the mirror (wait, at most
    # musicbrainz_mirror_wait_seconds), or fail the lookup (fail).
    musicbrainz_mirror_fallback: Literal["public_rate_limited", "wait", "fail"] = (
        "public_rate_limited"
    )
    # How long one lookup waits for the mirror under musicbrainz_mirror_fallback = wait.
    musicbrainz_mirror_wait_seconds: int = Field(default=300, ge=10, le=3600)
    # How often system.status asks the mirror whether it answers, in the background (minutes;
    # 0: only what lookups saw).
    musicbrainz_mirror_health_check_minutes: int = Field(default=5, ge=0, le=120)
    # How long the mirror must not answer before system.status reports a long outage.
    musicbrainz_mirror_alert_minutes: int = Field(default=10, ge=1, le=1440)
    # 0.8.x (unreleased): how often a mirror request answered "busy" (HTTP 503 or 504: its
    # Solr search ran out of time on cold caches) is asked the mirror again, after 2, 4, 8 ...
    # seconds, before it counts toward the shared cooldown and goes to
    # musicbrainz_mirror_fallback (default 3; 0: at once, as before).
    musicbrainz_mirror_busy_retries: int = Field(default=3, ge=0, le=8)
    # 0.8.x (unreleased): the longest one MusicBrainz browse (a release group's editions with
    # their recordings, a recording's releases, an act's singles) may take in all, its answer
    # included (seconds; default 60); past it the browse is a slow answer: from a mirror it goes
    # to musicbrainz_mirror_fallback, and it never counts toward the cooldown.
    musicbrainz_browse_time_limit_seconds: int = Field(default=60, ge=10, le=600)
    # A joint credit whose MusicBrainz ids name one member (a file credited "Eric Burdon & War"
    # that carries War's id alone, so Plex files the album under War after every resync):
    # plex.check diagnoses it (id_diagnosis id_names_one_member), leaves it out of the resync
    # and offers library.joint_credit_ids.preview, which rewrites the ids to the full credit's
    # (diagnose_and_offer, default; never automatic), diagnoses only (diagnose_only), or
    # neither checks nor rewrites (off).
    plex_check_joint_credit_ids: Literal["diagnose_and_offer", "diagnose_only", "off"] = (
        "diagnose_and_offer"
    )
    # Where the joint-credit rewrite finds the members' ids: the research store and the cached
    # MusicBrainz artist credits first, then a MusicBrainz lookup of the file's release and
    # recording (cached_then_lookup, default), or the stored and cached answers only
    # (cached_only).
    joint_credit_ids_lookups: Literal["cached_then_lookup", "cached_only"] = "cached_then_lookup"
    # library.duplicates.user_data.audit / .restore: reading a large Plex database backup from a
    # hard disk can take many minutes per call, so a Plex database backup is read once per
    # identity (path, size, modification time) and kept for the server's lifetime
    # (server_lifetime, default), or read again by every call (off).
    duplicate_user_data_backup_cache: Literal["server_lifetime", "off"] = "server_lifetime"
    # The restore execute reuses the preview's bound plan when the backups, the settings and the
    # removal and carry journals are unchanged, still checking each target's current Plex data
    # and file before writing it (reuse_preview, default), or plans again (replan).
    duplicate_user_data_restore_plan: Literal["reuse_preview", "replan"] = "reuse_preview"
    # The retained copies' live Plex data is read by the rating keys the backup names (multi-item
    # requests, each confirmed by its file's path) before any path lookup (backup_keys_first,
    # default), or by one path lookup per copy (paths: each costs Plex a pass over its media
    # parts).
    duplicate_user_data_live_lookup: Literal["backup_keys_first", "paths"] = "backup_keys_first"
    # How many files the audit and the restore check or read at once on the network share (the
    # retained copies' existence, the removed copies' frames in managed recovery); 1: one by one.
    duplicate_user_data_read_workers: int = Field(default=8, ge=1, le=32)
    # -- Credited names, the duplicates audit's album scope, standing refusals and receipts --
    # One artist credited under a joint-looking name (MusicBrainz credits "Eric Burdon Declares
    # 'War'" to War alone, credited as "Eric Burdon & War"; the file's id is right and Plex
    # shows the artist's own name): plex.check counts the album-artist difference as accepted
    # (credited_name; synchronized when nothing else differs; accept, default), or reports it as
    # a difference with id_diagnosis credited_name (report). Either way the file is left out of
    # the resync, which cannot hold.
    plex_check_credited_names: Literal["accept", "report"] = "accept"
    plex_check_leading_album_article: bool = True
    # library.duplicates.audit applies duplicate_copies_album_scope as the removal does, so a
    # report does not offer groups the removal then refuses as different_albums: a group whose
    # copies are on different albums is reported kept_by_album_scope with its albums and no
    # remove_paths (kept_by_album_scope, default), or as copies with not_removable
    # different_albums (copies).
    duplicates_audit_album_scope: Literal["kept_by_album_scope", "copies"] = "kept_by_album_scope"
    # A batches preview checks whether a remembered group refusal still stands with every member
    # of the group, reading members the call did not name from the Library database
    # (all_members, default; no file is read), or only when every member is named (named_only:
    # such groups are previewed again and refused again).
    duplicates_standing_refusal_members: Literal["all_members", "named_only"] = "all_members"
    # Standing refusals whose code is transient (playlists_unreadable, user_data_unreadable:
    # Plex did not answer) are expired when a batches preview reads them, so their groups are
    # planned again (expire_on_read, default; older records would otherwise keep skipping their
    # groups), or stand until their age passes (keep).
    duplicates_transient_refusals: Literal["expire_on_read", "keep"] = "expire_on_read"
    # The removal receipts (library.duplicates.remove.execute and .batches.execute) name, per
    # group, what was carried to the kept copy (ratings, plays, playlists, collections, labels,
    # file frames, or "nothing to carry") and the user-data journal's run id (per_group,
    # default), or only the carry ids (ids_only).
    duplicates_receipt_user_data: Literal["per_group", "ids_only"] = "per_group"
    # A batches preview whose named paths are mostly no longer Library files says report_stale
    # at the top (the newest report's age, the share of paths gone, "run library.duplicates.audit
    # again") when at least this percentage is gone (0: never).
    duplicates_report_stale_percent: int = Field(default=50, ge=0, le=100)
    # Same-name acts in one Plex artist: when the agent-match preview finds a minority act's
    # files (distinct_act_same_name), it offers a reviewer the split: the majority act's
    # MusicBrainz artist id written to the majority's files that carry none (preview-bound,
    # never the next step; offer, default), or only the split note (off).
    plex_agent_match_split_offer: Literal["offer", "off"] = "offer"
    # -- Plex posters, shared containers, database-backup logs, RIFF-wrapped MP3s and
    # joint-credit tails --
    # A Plex poster that cannot be fetched (HTTP 404: an album pointing at a
    # /library/metadata/<k>/thumb/<ts> image Plex no longer has) or that is absent while the
    # file embeds a cover is a difference (poster_missing, default): plex.check reports it and
    # plex.sync and the resync upload the file's cover; presence_only calls such a poster
    # "present" and the album synchronized.
    plex_check_unfetchable_poster: Literal["poster_missing", "presence_only"] = "poster_missing"
    # A poster less than half the size of the cover the file embeds (its longer side, capped at
    # plex_poster_upload_max_pixels) is not that cover (Plex can re-create an album under a new
    # rating key with a 300 px poster instead of the reviewed 3000 px cover): plex.check reports
    # it different_image and the poster step uploads the cover again (smaller_is_different,
    # default), or only the picture is compared (ignore).
    plex_check_poster_size: Literal["smaller_is_different", "ignore"] = "smaller_is_different"
    # A cover sent to Plex (plex.sync, the resync, plex.posters.repair) that is over Plex's 10 MB
    # upload limit is sent as a re-encoded JPEG copy at most this many pixels on its longer
    # side (Plex refuses a larger upload, an 11 MB PNG for example); the file's own cover is
    # untouched.
    plex_poster_upload_max_pixels: int = Field(default=3000, ge=600, le=8192)
    # The JPEG quality of that copy (a smaller copy is tried only when it is still too big).
    plex_poster_upload_jpeg_quality: int = Field(default=90, ge=50, le=100)
    # How many album posters plex.posters.audit fetches at once.
    plex_poster_audit_workers: int = Field(default=4, ge=1, le=16)
    # plex.posters.repair uploads an album's cover when more than half of its covered tracks
    # embed the same image (strict_majority, default; otherwise the album is held as
    # covers_disagree for a reviewer), or the image most of them embed (plurality).
    plex_poster_repair_cover_choice: Literal["strict_majority", "plurality"] = "strict_majority"
    # Albums whose Plex poster is missing and whose files embed no cover: plex.posters.audit and
    # plex.posters.misidentified.audit call one misidentified when its folder's artist is not
    # an artist its tags name, or its tags are placeholders ("[Unknown Album]", title "title";
    # folder_and_placeholders, default), only for placeholders (placeholders_only), or list
    # them all as no_embedded_cover (off). next_step: library.deep_research on their paths.
    plex_poster_misidentified_check: Literal[
        "folder_and_placeholders", "placeholders_only", "off"
    ] = "folder_and_placeholders"
    # 0.8.59: the folder names that hold a library or part of it, never an artist or an album
    # (comma-separated, compared ignoring case and accents): the misidentified-album check's
    # folder artist and a live show's act stop at them (domain/placeholder_tags). The default
    # is generic; a library's own bucket folders are the user's to add.
    library_container_folders: str = ", ".join(DEFAULT_LIBRARY_CONTAINER_FOLDERS)
    # plex.regroup (and the post-scan sweep's regroup): a container that holds the album's
    # tracks and other tracks too (one folder of two albums spread over several containers, one
    # of them mixing both albums and another act's tracks, for example) is left alone and the
    # album's tracks in it are moved one by one to the album their tags name (move_tracks,
    # default; bound into the confirmation), or the container is refused (refuse:
    # shared_container).
    plex_regroup_shared_containers: Literal["move_tracks", "refuse"] = "move_tracks"
    # plex_health's database backups when plex_database_folder is not set or not reachable
    # (on a NAS whose Plex Databases folder is not shared, for example, the check would only
    # say not_configured): read the last database-backup runs from Plex's own log download
    # (GET /diagnostics/logs, read-only; plex_logs, default), or nothing (off).
    plex_database_backup_fallback: Literal["plex_logs", "off"] = "plex_logs"
    # The log download is read at most once in this many hours.
    plex_database_backup_log_hours: int = Field(default=12, ge=1, le=168)
    # An MPEG audio stream wrapped in a RIFF/WAVE container under an .mp3 name (which ffmpeg
    # refuses): review.damaged_sources.list and library.riff_wrapped_mp3.candidates offer the
    # lossless remux (the MPEG frames copied into a plain MP3 with the tags, the original in
    # managed recovery; offer, default), or nothing (off).
    riff_wrapped_mp3_repair: Literal["offer", "off"] = "offer"
    # Joint credits (plex.check's joint-credit diagnosis, library.joint_credit_ids.audit and
    # .preview): a possessive or generic tail ("Percy Faith and His Orchestra", "Willie Nelson &
    # Family", "Mickey Mouse & Friends", "... And The Gang") is no act of its own, so the credit
    # names one act (not_acts, default: splitting them yields many false id_names_one_member
    # findings), or it is split as an act (split).
    joint_credit_non_act_tails: Literal["not_acts", "split"] = "not_acts"
    # Before a credit is called joint, a MusicBrainz artist whose name or alias is the whole
    # credit is looked up (cached; "Prince and The Revolution", "Neil Young & Crazy Horse" are
    # one artist each): when the stored id is that artist the file is single_act, not a joint
    # credit, with or without a release or recording id (artist_search, default), or no such
    # lookup is made (off). Online lookups follow joint_credit_ids_lookups.
    joint_credit_single_artist_check: Literal["artist_search", "off"] = "artist_search"
    # 0.8.4 (part C): how long the library statistics snapshots are kept
    # (application/library_statistics.py, library.statistics.*; the Home charts and Analytics
    # read them): every snapshot for 90 days, then the last one of each local day up to two
    # years, then the last one of each week (standard, default); every snapshot for 30 days,
    # then one a day up to a year, then one a week (compact); or every snapshot (keep_all).
    library_statistics_retention: Literal["standard", "compact", "keep_all"] = "standard"
    # 0.8.11: the starting profile settings start from
    # (application/settings_presets.py). Recommended (default) is today's defaults; careful,
    # hands_off and tags_only change a few of them. A setting whose value differs from the chosen
    # profile's is "changed from profile" in the desktop, which can reset it; settings.presets
    # lists the profiles. Choosing a profile here changes no other setting: the desktop's Change
    # profile sets its values as unsaved changes, and settings.update takes them like any other.
    settings_starting_profile: Literal["recommended", "careful", "hands_off", "tags_only"] = (
        "recommended"
    )
    # 0.8.11: the desktop's "Always show advanced" switch. Off (default):
    # each Settings group folds its advanced settings under "Advanced · N settings"; on: every
    # group shows them unfolded. Only the desktop reads it; it saves the moment it is switched.
    settings_show_advanced: bool = False
    # The Albums view (Library's Tracks | Albums switch; application/album_index.py,
    # library.albums.list): an album whose cover (its tracks' majority picture, from the cover
    # facts) is shorter than this on its shorter side is "Small cover" (300 px by default). A
    # setting of its own, not reviewed_cover_min_pixels (the writer's preferred minimum).
    albums_small_cover_min_pixels: int = Field(default=300, ge=50, le=3000)
    # How the Albums view tells a live show, whose cover is the show's poster if one exists
    # (never flagged for its shape) and whose Why sentence states the poster rule: most of its
    # tracks carry the genre "Live Performance" (genre, default), its title names a date and a
    # venue or a concert ("1977-05-08: Barton Hall", "Cornell, 1977-05-08", "Live at ...")
    # (title_pattern), either of the two (either), or never (off).
    albums_live_show_detection: Literal["genre", "title_pattern", "either", "off"] = "genre"
    # 0.8.61: the Missing albums report (application/missing_albums.py,
    # library.missing_albums.report): the release groups MusicBrainz lists for an artist that
    # the Library lacks. Which release types it lists when a run names none: albums and EPs
    # (default), albums only, albums with EPs, live albums and compilations, or every type
    # (singles and other releases too).
    missing_albums_types: Literal[
        "albums_and_eps", "albums", "albums_eps_live_compilations", "all"
    ] = "albums_and_eps"
    # Whether it leaves out release groups whose every release is a promotion, a bootleg or a
    # pseudo-release (MusicBrainz's own default discography; on by default).
    missing_albums_official_only: bool = True
    # Whether an album of the artist whose files are not matched to MusicBrainz counts as the
    # release group of the same normalized title (on by default). Matched files always count by
    # their release group id.
    missing_albums_title_match: bool = True
    # 0.8.14: the cover facts (application/cover_fact_reader.py, cover_facts, migration
    # 0083) behind the Albums view's Small cover and Mixed covers. How many files the Read cover
    # facts job (library.cover_facts.read) reads at once: 1-4, default 2 (gentle on a network
    # share; each read is the tag picture only, never the audio).
    cover_facts_read_workers: int = Field(default=2, ge=1, le=4)
    # 0.8.35 (part QD): how many worker processes per-item Python work uses
    # (application/parallel_work: classifying every track, parsing tags): 0, the default, is
    # automatic (the physical cores minus two, fewer when free memory is short), 1 keeps the work
    # in the program's own process. Each worker runs below normal priority. Machine-local: it
    # describes this computer.
    worker_processes: int = Field(default=0, ge=0, le=32)
    # 0.8.35 (part QD): how many files are read from the network share at once by the work that
    # reads one file per item in worker processes (at most worker_processes of them). Measured on
    # a gigabit share: tag reads scale to about 8 at once, then the link and the NAS's disks are the
    # limit. Machine-local: it describes this computer's path to the share.
    nas_read_lanes: int = Field(default=8, ge=1, le=32)
    # 0.8.14: whether a scan records the cover facts of each file it inspects from the tag
    # it loaded anyway (record, default: one decode of an ID3 front cover for its difference hash,
    # "no picture" for a file without one; nothing more is read), or not (off: the Read cover
    # facts job reads them later).
    cover_facts_at_scan: Literal["record", "off"] = "record"
    # 0.8.15: whether the cover facts a write left stale (a Library file whose size or
    # modification time the write changed: Review, Full Auto, batch writes, tools, conversions,
    # Undo, restores) are read again right after the write, in the background (record, default:
    # the tag picture only, one decode), or left stale until the Read cover facts job (skip).
    cover_facts_at_write: Literal["record", "skip"] = "record"
    # 0.8.17 (application/mixed_covers.py): the album's main cover that Use the album's
    # main cover writes to a Mixed covers album's odd tracks: the picture most of the album's
    # tracks carry (most_tracks, default) or the one the tracks in the folder that holds most of
    # the album carry (album_folder). Stand-ins are never the main cover; a tie is decided by
    # mixed_covers_ties.
    mixed_covers_main_cover: Literal["most_tracks", "album_folder"] = "most_tracks"
    # 0.8.17: whether a compilation album (album artist Various Artists; the fix's
    # preview also reads the compilation flag) is left out of Mixed covers and its fix (leave,
    # default, ruling (ar): each track keeps its own original cover) or included (include).
    mixed_covers_compilations: Literal["leave", "include"] = "leave"
    # 0.8.19: a Mixed covers album whose most common pictures tie (no clear main cover)
    # is offered for the user to pick the picture in the pre-review (ask, default: never an
    # automatic tie-break) or left out as a tie (leave, as 0.8.17 did).
    mixed_covers_ties: Literal["ask", "leave"] = "ask"
    # 0.8.21, ruling (dm): genres that are junk, never a real genre (case and
    # spacing ignored; a joined value that names one is junk too). A junk genre counts as no
    # genre everywhere: no proposal, carry or write keeps it, Review shows no genre, and
    # library.genres.repair restores the real genre.
    # Ruling (do): BadMusic, Other, genre, General Unclassifiable, default, Miscellaneous, misc,
    # Unknown, None, Various, rp and "(garbled text)" (any value with mojibake characters).
    junk_genres: list[str] = Field(
        default_factory=lambda: list(_default_junk_genres()), max_length=50
    )
    # Ruling (dn): one spelling per genre, the most common spelling among its case and spacing
    # variants in the library, in the files and Analytics' labels (most_common, default); or
    # every spelling as it is (leave).
    genre_spelling: Literal["most_common", "leave"] = "most_common"
    # Ruling (dp): a track may carry several genres (multiple, default; written as real
    # multi-values, never as one joined "A/B" text) or one, the most applicable by research
    # evidence (single). A list value reduces under the same rule.
    genre_values: Literal["multiple", "single"] = "multiple"
    # 0.8.36 part LM: how a file stores several genres (domain/genre_values). plex (default):
    # what Plex splits: ID3v2.4 and Vorbis/APE separate values, one value joined with ";" in
    # ID3v2.3, MP4 and WMA; separate: each format's own list (ID3v2.3 joined with "/", several
    # MP4 and WMA values); semicolon: one value joined with ";" in every format.
    genre_multi_value_format: Literal["plex", "separate", "semicolon"] = "plex"
    genre_hierarchy: Literal["off", "prefer_specific"] = "off"
    genre_discogs_styles: bool = True
    # 0.8.58: research adds the proven Discogs release's matching styles to
    # its proposals as genres, under their MusicBrainz names (application/discogs_style_genres).
    # Off (default): styles reach a track only through the explicit Discogs styles offer.
    genre_discogs_style_proposals: bool = False
    genre_lastfm_tags: bool = False
    # Ruling (dq): a descriptor genre (genre_descriptor_values) keeps the descriptor and adds the
    # real style (add_style, default) or is replaced by the style (replace; also under single).
    genre_descriptors: Literal["add_style", "replace"] = "add_style"
    genre_descriptor_values: list[str] = Field(
        default_factory=lambda: list(_default_descriptors()), max_length=50
    )
    # Ruling (dq): content labels, which describe what the files are, are never changed.
    genre_content_labels: list[str] = Field(
        default_factory=lambda: list(_default_content_labels()), max_length=50
    )
    # Ruling (dr): the merge map, "From=To" per line, matched case-insensitively; "General *=*"
    # and "* Music=*" are patterns, and a line mapping a value to itself is an exception.
    genre_merges: list[str] = Field(
        default_factory=lambda: list(_default_genre_merges()), max_length=500
    )
    # library.genres.repair: where a real genre comes from, in this order (by default:
    # MusicBrainz's genre of the identified recording, release or release group; the earliest
    # pre-write backup's genre, from the journal; a mirror copy's genre). Each at most once.
    genre_restore_sources: list[Literal["musicbrainz", "backups", "mirrors"]] = Field(
        default_factory=_default_genre_restore_sources, min_length=1, max_length=3
    )
    # Which files the repair plans: junk and missing genres (junk_and_missing, default) or junk
    # genres only (junk_only). Minority spellings are planned under genre_spelling most_common.
    genre_repair_scope: Literal["junk_and_missing", "junk_only"] = "junk_and_missing"
    # Machine-local: the folders that mirror each Library root (a backup copy of the music),
    # "<library root>=<mirror folder>" per line, read (never written) for a file's genre at its
    # earliest known relative path, in order.
    genre_restore_mirror_roots: list[str] = Field(default_factory=list, max_length=8)
    # 0.8.37 part QX: genres an older write lost. Before 0.8.36 a FLAC, Ogg, MP4, WMA or APE
    # write kept only a file's first genre. The genre repair proposes giving such a file back
    # the genres its earliest backup held when the write kept the first genre (collapsed,
    # default), also when a later write changed the first genre (all), or not at all (off).
    genre_loss_restore: Literal["collapsed", "all", "off"] = "collapsed"
    # 0.8.17: the cache volume's free share under which the desktop's banner warns (15 %
    # by default) and under which it becomes a danger banner (5 %); it shows again as free space
    # falls past each step below the warning (15, 10, 5, 2, 1 %). Machine-local: the cache is
    # this computer's.
    home_sections: list[HomeSection] = Field(default_factory=lambda: list(HOME_SECTION_LABELS))
    home_show_approval_pace: bool = True
    review_pace_min_decisions: int = Field(default=50, ge=2, le=10000)
    review_pace_min_bulk_actions: int = Field(default=10, ge=1, le=10000)
    review_pace_break_seconds: int = Field(default=120, ge=1, le=3600)
    review_pace_window_days: int = Field(default=30, ge=1, le=365)
    home_system_refresh_seconds: int = Field(default=30, ge=15, le=300)
    home_provider_refresh_minutes: int = Field(default=5, ge=1, le=60)
    home_recovery_warning_percent: int = Field(default=85, ge=1, le=100)
    home_backup_warning_days: int = Field(default=7, ge=1, le=365)
    home_acoustid_warning_days: int = Field(default=60, ge=1, le=365)
    # 0.8.59: how many days Home's Running and next keeps listing a
    # run whose program ended part-way (interrupted), with Continue. Display only: this
    # computer's (settings_profile._LOCAL_DISPLAY_FIELDS).
    home_interrupted_run_days: int = Field(default=14, ge=1, le=365)
    home_fpcalc_minimum_version: str = Field(
        default="1.6.2", pattern=r"^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$"
    )

    cache_space_warning_percent: int = Field(default=15, ge=1, le=50)
    cache_space_danger_percent: int = Field(default=5, ge=1, le=50)
    # 0.8.37 (part RP): field write policies (domain/field_policies). Per managed field, what a
    # proposal may do with it: change it as research proposes (propose, the default: today's
    # behaviour), fill it only when the file has no value (fill_if_empty; a junk genre counts as
    # none), change it only with strong evidence (strong_evidence_only: a certain recording match,
    # and for the release fields a certain release match too), or never (never_change). Review
    # shows a kept field as "kept by your field policy"; every approval, Full Auto, tranches and
    # the automatic rewrites keep it, and the Apply preview refuses a write that breaks a policy.
    field_policy_title: Literal[
        "propose", "fill_if_empty", "strong_evidence_only", "never_change"
    ] = "propose"
    field_policy_artist: Literal[
        "propose", "fill_if_empty", "strong_evidence_only", "never_change"
    ] = "propose"
    field_policy_album: Literal[
        "propose", "fill_if_empty", "strong_evidence_only", "never_change"
    ] = "propose"
    field_policy_date: Literal[
        "propose", "fill_if_empty", "strong_evidence_only", "never_change"
    ] = "propose"
    field_policy_genre: Literal[
        "propose", "fill_if_empty", "strong_evidence_only", "never_change"
    ] = "propose"
    field_policy_composer: Literal[
        "propose", "fill_if_empty", "strong_evidence_only", "never_change"
    ] = "propose"
    field_policy_producer: Literal[
        "propose", "fill_if_empty", "strong_evidence_only", "never_change"
    ] = "propose"
    field_policy_publisher: Literal[
        "propose", "fill_if_empty", "strong_evidence_only", "never_change"
    ] = "propose"
    field_policy_cover: Literal[
        "propose", "fill_if_empty", "strong_evidence_only", "never_change"
    ] = "propose"
    # Dedicated local audio analysis can fill a missing value after confirmation.
    field_policy_bpm: Policy = "fill_if_empty"
    field_policy_initial_key: Policy = "fill_if_empty"
    # Kept for older local settings and profiles. Model installation enables Mood.
    mood_analysis_enabled: bool = False
    mood_review_low_confidence: bool = False
    mood_playlist_include_low_confidence: bool = True
    mood_model_directory: str = Field(default="", max_length=4096)
    # 0.8.64: the overnight measurement of mood, tempo and
    # key (application/overnight_measure.py). Off, the default of a new installation (it reads
    # every Library file and keeps the processor busy for hours), or nightly in a local window of
    # whole or half hours (an end at or before the start ends the next morning; the same start
    # and end measure nothing), with what it measures. Mood is measured only while the optional
    # mood add-on is installed. It never writes a tag.
    overnight_measure: Literal["off", "nightly"] = "off"
    overnight_measure_start: str = Field(default="02:00", pattern=r"^([01][0-9]|2[0-3]):(00|30)$")
    overnight_measure_end: str = Field(default="06:30", pattern=r"^([01][0-9]|2[0-3]):(00|30)$")
    overnight_measure_tempo_key: bool = True
    overnight_measure_mood: bool = True
    # Whether the field policies leave a value the reviewer types in Review alone (exempt, the
    # default: the reviewer's own edit is written) or cover it too (apply).
    field_policy_reviewer_values: Literal["exempt", "apply"] = "exempt"
    # 0.8.37 (part RP): the full-decode verification audit (library.decode_verify.*). How its
    # findings are judged (domain/decode_verify.THRESHOLDS): strict, standard (default), lenient.
    decode_verify_sensitivity: Literal["strict", "standard", "lenient"] = "standard"
    # Whether a file the decode found damaged (or could not decode) is held like the other
    # damaged sources: Full Auto and Approve All leave it for manual review (hold, default), or
    # it is only listed (list).
    decode_verify_damaged_files: Literal["hold", "list"] = "hold"
    # Machine-local: how many files the audit decodes at once (each in a worker process of the
    # shared pool, at most worker_processes; 8, the measured knee, as nas_read_lanes), and the
    # pause after each file read from a network share (milliseconds; 0, the default, reads at
    # full speed).
    decode_verify_workers: int = Field(default=8, ge=1, le=16)
    decode_verify_share_pause_ms: int = Field(default=0, ge=0, le=5000)

    # Defaults for separately previewed Audio leveling runs.
    audio_leveling_method: Literal["tags", "mp3", "reencode"] = "tags"
    audio_leveling_mode: Literal["track", "album", "both"] = "track"
    audio_leveling_target_lufs: Literal[-18, -14, -16, -23] = -18
    audio_leveling_missing_only: bool = True
    audio_leveling_allow_lossy_reencode: bool = False
    audio_leveling_physical_both: Literal["album_and_tags", "tags_only"] = "album_and_tags"
    # 0.8.61: what the lossless gain method does to AAC files, in every leveling mode: AAC-LC
    # audio takes lossless frame gain (default), or every AAC file gets playback tags only.
    audio_leveling_aac_gain: Literal["lossless_gain", "tags_only"] = "lossless_gain"

    # 0.9.1: what Trim song starts and ends looks for: the shortest silence it reports, the
    # silence a cut leaves, and how loud the noise of a quiet stretch may be. The measurements
    # are kept whatever these are, so a change judges again without reading a file.
    audio_trim_silence_seconds: float = Field(default=3.0, ge=1.0, le=60.0)
    audio_trim_keep_seconds: float = Field(default=0.5, ge=0.0, le=5.0)
    audio_trim_silence_level_db: int = Field(default=-60, ge=-80, le=-40)

    # 0.9.11: the Sound workshop. Bits of a lossless file made from a lossy song: 16, dithered,
    # or 24. A conversion can choose its own.
    sound_lossy_source_bits: Literal[16, 24] = 16
    # A saved recipe on songs that are new in the Library, once their tags are finished: no, only
    # copies in another folder, or also in the Library itself. It needs a recipe, and copies need
    # a folder; without them nothing runs. On this computer only: recipe and folder are here.
    sound_new_songs: Literal["no", "copies", "library"] = "no"
    sound_new_songs_recipe: str = Field(default="", max_length=128)
    sound_new_songs_folder: str = Field(default="", max_length=32_767)
    # Whether a song with sound added to it may take its original's place, asked each time and
    # with the original in the backup. Enforced, but without a row in Settings until the workshop
    # has a step that adds sound. On this computer only, so that no profile turns it on unseen.
    sound_enhanced_may_replace: bool = False

    # Settings used by the original loudness-tag audit and writes.
    loudness_tags_enabled: bool = False
    loudness_tags_reference_lufs: int = Field(default=-18, ge=-30, le=-10)
    loudness_tags_album: bool = True
    loudness_tags_true_peak: bool = True
    loudness_tags_write_mode: Literal["missing", "recompute"] = "missing"

    # 0.8.61: how old a track's MusicBrainz match must be before Check matched tracks against
    # MusicBrainz (library.musicbrainz_recheck.start) compares it with MusicBrainz again. A
    # match counts from its approval or from its last check, whichever is newer; every_match
    # checks every matched track.
    musicbrainz_recheck_age: Literal[
        "every_match", "30_days", "90_days", "180_days", "365_days"
    ] = "90_days"

    # -- 0.8.62 (plugins that propose): Settings > Plugins --
    # Whether any plugin may run: off (default: plugins run code someone else wrote), or the
    # plugins on the reviewed list (and, in developer mode, plugins in development), each
    # enabled on its own. Machine-local: a profile never turns plugins on.
    plugins_allowed: Literal["off", "reviewed"] = "off"
    # Where plugins are unpacked: empty (the data folder's "plugins"), or a folder outside every
    # library root and the backup folder. Machine-local.
    plugin_folder: str | None = None
    # Developer mode: unsigned plugins from the plugin folder's "development" folder may be
    # installed, with an "In development" badge. Machine-local, changed only in desktop Settings.
    plugins_developer_mode: bool = False
    # Whether the API, MCP and the command line may install and update plugins and grant
    # their permissions (always with a preview and a confirmation). Machine-local, changed only
    # in desktop Settings.
    plugin_automation_installs: bool = True
    # The limits every plugin run gets; a plugin's own limits may only be lower.
    plugin_batch_time_limit_seconds: int = Field(default=60, ge=5, le=600)
    plugin_memory_limit_mb: int = Field(default=512, ge=256, le=2048)
    # The share of this computer's processors one plugin may use (the plugin-host process's hard
    # cap: a Windows job's CPU rate, a Linux cgroup's quota). Machine-local.
    plugin_cpu_limit_percent: int = Field(default=50, ge=10, le=100)
    plugin_proposals_per_run: int = Field(default=500, ge=1, le=5000)
    plugin_proposals_per_day: int = Field(default=2000, ge=1, le=20000)
    # When a plugin is removed: its proposals still waiting in Review are withdrawn (withdraw,
    # default) or kept (keep); its history always stays.
    plugin_removal_proposals: Literal["withdraw", "keep"] = "withdraw"
    # Whether evidence a plugin's source supplies may join Deep Research (on, default; always
    # labelled with the plugin's name), or stays out of it (off).
    plugin_evidence_in_deep_research: bool = True

    @field_validator("notification_sounds", mode="before")
    @classmethod
    def _saved_notification_sounds(cls, value: object) -> object:
        """Read earlier choices without adding them to the two public options."""
        if value == "off":
            return "never"
        if value == "warnings":
            return "attention"
        return value

    @field_validator("plugin_folder")
    @classmethod
    def _validate_plugin_folder(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if not clean:
            return None
        if len(clean) > 1024 or "\x00" in clean or not Path(clean).is_absolute():
            raise ValueError("The plugin folder is a full path, such as D:\\Plugins.")
        return clean

    @field_validator(
        "acoustid_credential_ref",
        "plex_credential_ref",
        "fanarttv_credential_ref",
        "theaudiodb_credential_ref",
        "lastfm_credential_ref",
        "brave_search_credential_ref",
        "discogs_credential_ref",
    )
    @classmethod
    def _validate_provider_reference(cls, value: str | None) -> str | None:
        if value is None or (value.startswith("keyring:") and len(value) > len("keyring:")):
            return value
        raise ValueError("Provider credentials must use a keyring reference.")

    @field_validator("github_credential_ref")
    @classmethod
    def _validate_github_reference(cls, value: str | None) -> str | None:
        """0.7.74: the rule Store Token… applies (``keyring:<service>/<name>``, never a token).

        A bare ``keyring:beatneat`` names no token that could be stored or read, so it is
        refused; a pasted token is refused with a pointer to Store Token…, not only as "not a
        keyring reference".
        """

        if value is None:
            return None
        problem = github_reference_problem(value)
        if problem is not None:
            raise ValueError(problem)
        return value

    @model_validator(mode="before")
    @classmethod
    def _retired_settings(cls, data: Any) -> Any:
        """Read the fields a release retired (0.7.71).

        ``reviewer_decision_stale_holds`` (0.7.70, replaced by ``reviewer_decision_stale_route``):
        every saved document carries every field, so a 0.7.70 document stores ``true`` whether
        or not anyone chose it; it is dropped and the new default applies (``false`` meant the
        ordinary route, the new default). A document that names the new field keeps its value.

        0.8.59: a choice a release retired (``RETIRED_SETTING_VALUES``) reads as its replacement,
        so every saved document and settings profile still opens.
        """

        if isinstance(data, dict) and RETIRED_STALE_HOLDS_FIELD in data:
            data = dict(data)
            data.pop(RETIRED_STALE_HOLDS_FIELD)
        retired = retired_setting_values(data)
        if retired:
            data = dict(data)
            for value in retired:
                data[value.field] = value.replacement
        return data

    @field_validator("duplicate_reaudit_use_backup_copies", mode="before")
    @classmethod
    def _backup_copies_choice(cls, value: object) -> object:
        """0.8.59: the choice replaced an unreleased on/off of the same name during the build;
        a document saved with it reads as the choice it stood for (on: the default, off: off)."""

        if isinstance(value, bool):
            return "exact_and_originals" if value else "off"
        return value

    @field_validator("artwork_discogs_single_countries")
    @classmethod
    def _validate_discogs_countries(cls, value: str) -> str:
        """0.7.71: at most eight comma-separated Discogs country names, each once."""

        return ", ".join(discogs_country_names(value))

    @field_validator("album_choice_date_source_order")
    @classmethod
    def _validate_date_source_order(cls, value: str) -> str:
        """0.7.90, rule (ak): known date sources, each once, in the order given."""

        return ", ".join(date_source_order(value))

    @field_validator("artist_name_preferred_spellings")
    @classmethod
    def _validate_preferred_spellings(cls, value: str) -> str:
        """0.7.90, rule (af): "variant = preferred" pairs, each variant once."""

        return preferred_spellings_text(preferred_spellings(value))

    @field_validator("artist_names_alphabet_languages")
    @classmethod
    def _validate_alphabet_languages(cls, value: str) -> str:
        """0.9.8: MusicBrainz locales, at least one, written "en, ja"."""

        return ", ".join(parse_languages(value))

    @field_validator("artist_names_alphabet_scripts")
    @classmethod
    def _validate_alphabet_scripts(cls, value: str) -> str:
        """0.9.8: the alphabets you read, by their plain names, at least one."""

        return scripts_text(parse_scripts(value))

    @field_validator("representative_cover_keyword_overrides")
    @classmethod
    def _validate_keyword_overrides(cls, value: str) -> str:
        """0.7.96: "source = keywords" pairs, each source once."""

        return keyword_overrides_text(keyword_overrides(value))

    @field_validator("content_speech_model")
    @classmethod
    def _validate_speech_model(cls, value: str) -> str:
        """0.7.96: a model name or a local folder, never a URL."""

        text = value.strip()
        if not text or "://" in text or any(ord(character) < 32 for character in text):
            raise ValueError("The speech model must be a model name or a local folder.")
        return text

    @field_validator("album_choice_charity_ensemble_names")
    @classmethod
    def _validate_charity_names(cls, value: str) -> str:
        """0.7.90, rule (ag): at most 64 ensemble names, each once."""

        return join_names(name_list(value, label="charity ensemble name"))

    @field_validator("plex_various_artists_convention_albums")
    @classmethod
    def _validate_convention_albums(cls, value: str) -> str:
        """0.7.90: at most 64 album titles, each once."""

        return join_names(name_list(value, label="convention album"))

    @field_validator("library_container_folders")
    @classmethod
    def _validate_library_container_folders(cls, value: str) -> str:
        """0.8.59: at most 32 folder names (not paths), each once."""

        names = name_list(value, label="library container folder", maximum=32)
        if any("\\" in name or "/" in name or ":" in name for name in names):
            raise ValueError("A library container folder is a folder name, not a path.")
        return join_names(names)

    @field_validator("jriver_own_fields")
    @classmethod
    def _validate_jriver_own_fields(cls, value: str) -> str:
        """0.8.64: at most 16 JRiver field names, each once."""

        return join_names(name_list(value, label="JRiver field", maximum=16))

    @field_validator("credit_model_composer_names")
    @classmethod
    def _validate_composer_names(cls, value: str) -> str:
        """0.7.79: at most 64 composer names, each once."""

        return join_names(composer_name_list(value))

    @field_validator("media_server_trusted_certificates")
    @classmethod
    def _validate_trusted_certificates(
        cls, value: list[TrustedCertificate]
    ) -> list[TrustedCertificate]:
        return list(validate_trusted_certificates(value))

    @field_validator("media_server_kodi")
    @classmethod
    def _validate_kodi_devices(cls, value: list[KodiConnection]) -> list[KodiConnection]:
        return list(validate_kodi_devices(value))

    @field_validator("trusted_tag_folders")
    @classmethod
    def _validate_trusted_tag_folders(cls, value: list[str]) -> list[str]:
        seen: set[Path] = set()
        rules: list[str] = []
        for entry in value:
            rule = entry.strip()
            normal = rule.startswith("!")
            folder = Path(rule.removeprefix("!").strip())
            if (
                not folder.is_absolute()
                or ".." in folder.parts
                or folder in seen
                or len(rule) > 4096
                or any(c in entry for c in "\x00\r\n")
            ):
                from beatneat.ui.messages_folder_trust import FOLDER_TRUST_INVALID

                raise ValueError(FOLDER_TRUST_INVALID())
            seen.add(folder)
            rules.append(("!" if normal else "") + str(folder))
        return rules

    @field_validator("intake_playlist")
    @classmethod
    def _inbox_playlist(cls, value: str) -> str:
        from beatneat.domain.inbox import checked_choice

        return str(checked_choice("playlist", value) or "")

    @field_validator("intake_playlist_programs")
    @classmethod
    def _inbox_programs(cls, value: list[str]) -> list[str]:
        from beatneat.domain.inbox import checked_choice

        return list(checked_choice("playlist_programs", value))

    @field_validator("intake_playlist_folder")
    @classmethod
    def _inbox_playlist_folder(cls, value: str) -> str:
        from beatneat.domain.inbox import checked_choice

        return str(checked_choice("playlist_folder", value or None) or "")

    @field_validator("intake_folders")
    @classmethod
    def _validate_intake_folders(cls, value: list[str]) -> list[str]:
        paths = [Path(entry.strip()).expanduser() for entry in value]
        if any(
            not path.is_absolute() or any(char in str(path) for char in "\x00\r\n")
            for path in paths
        ):
            raise ValueError("Choose an absolute folder for each intake location.")
        return [str(path) for path in dict.fromkeys(paths)]

    @field_validator("fingerprint_skip_folders")
    @classmethod
    def _validate_fingerprint_skip_folders(cls, value: list[str]) -> list[str]:
        """0.7.87: non-empty folder names or paths of at most 260 characters, each once."""

        cleaned: list[str] = []
        for entry in value:
            text = entry.strip()
            if not text or len(text) > 260 or chr(0) in text:
                raise ValueError(
                    "fingerprint_skip_folders holds folder names or paths of 1-260 characters."
                )
            if text.casefold() not in {item.casefold() for item in cleaned}:
                cleaned.append(text)
        return cleaned

    @field_validator("duplicate_copies_analysis_skip_folders")
    @classmethod
    def _validate_analysis_skip_folders(cls, value: list[str]) -> list[str]:
        """0.7.88: non-empty folder names or paths of at most 260 characters, each once."""

        cleaned: list[str] = []
        for entry in value:
            text = entry.strip()
            if not text or len(text) > 260 or chr(0) in text:
                raise ValueError(
                    "duplicate_copies_analysis_skip_folders holds folder names or paths of "
                    "1-260 characters."
                )
            if text.casefold() not in {item.casefold() for item in cleaned}:
                cleaned.append(text)
        return cleaned

    @field_validator("duplicate_copies_quality_factors")
    @classmethod
    def _validate_quality_factors(cls, value: list[str]) -> list[str]:
        """0.7.88: known factors, each once, in the order given."""

        return list(validate_factors(value))

    @field_validator("duplicate_copies_quality_codec_equivalence")
    @classmethod
    def _validate_codec_equivalence(cls, value: dict[str, int]) -> dict[str, int]:
        """0.7.88: known lossy codecs, whole percentages of 25-400 (MP3 is 100)."""

        return validate_codec_equivalence(value)

    @field_validator("representative_cover_kinds")
    @classmethod
    def _validate_representative_cover_kinds(cls, value: list[str]) -> list[str]:
        """0.7.86: artist_album, artist_photo and keyword_image, each at most once, in order."""

        return list(searched_kinds(value))

    @field_validator("tag_editor_custom_fields")
    @classmethod
    def _distinct_custom_tag_names(cls, value: list[str]) -> list[str]:
        if len(value) != len({name.casefold() for name in value}):
            raise ValueError("List each custom tag name once.")
        return value

    @field_validator("junk_genres")
    @classmethod
    def _validate_junk_genres(cls, value: list[str]) -> list[str]:
        """0.8.21, ruling (dm): distinct names (case and spacing ignored),
        1-100 characters each, no separator ("/", ";")."""

        from beatneat.domain.genre_policy import MAX_GENRE_LENGTH, compact_genre, genre_key

        cleaned: list[str] = []
        seen: set[str] = set()
        for item in value:
            name = compact_genre(item)
            if name is None:
                continue
            if len(name) > MAX_GENRE_LENGTH or any(mark in name for mark in "/;\x00"):
                raise ValueError(
                    "A junk genre is one genre name of at most 100 characters, without '/' or ';'."
                )
            key = genre_key(name)
            if key not in seen:
                seen.add(key)
                cleaned.append(name)
        return cleaned

    @field_validator("genre_descriptor_values", "genre_content_labels")
    @classmethod
    def _validate_genre_labels(cls, value: list[str]) -> list[str]:
        from beatneat.domain.genre_vocabulary import validate_labels

        return validate_labels(value)

    @field_validator("genre_merges")
    @classmethod
    def _validate_genre_merges(cls, value: list[str]) -> list[str]:
        from beatneat.domain.genre_vocabulary import validate_merges

        return validate_merges(value)

    @field_validator("genre_restore_sources")
    @classmethod
    def _validate_genre_restore_sources(cls, value: list[str]) -> list[str]:
        """Each source at most once, in the given order."""

        if len(set(value)) != len(value):
            raise ValueError("genre_restore_sources names a source twice.")
        return list(value)

    @field_validator("genre_restore_mirror_roots", "backup_compare_mirror_roots")
    @classmethod
    def _validate_genre_restore_mirror_roots(cls, value: list[str]) -> list[str]:
        """Each line "<library root>=<mirror folder>", both absolute."""

        from beatneat.domain.genre_restore import parse_mirror_root

        return [parse_mirror_root(item).text for item in value if item.strip()]

    @field_validator("duplicate_copies_location_priority")
    @classmethod
    def _validate_location_priority(cls, value: list[str]) -> list[str]:
        """0.7.61: absolute folders and exactly one "*" (every other folder), each once."""

        return list(validate_location_priority(value))

    @field_validator("home_sections", mode="before")
    @classmethod
    def _drop_retired_home_sections(cls, value: Any) -> Any:
        """0.8.59: a section Home no longer has (``RETIRED_HOME_SECTIONS``) is left out."""

        if isinstance(value, list | tuple):
            return [
                section
                for section in value
                if not (isinstance(section, str) and section in RETIRED_HOME_SECTIONS)
            ]
        return value

    @field_validator("home_sections")
    @classmethod
    def _unique_home_sections(cls, value: list[HomeSection]) -> list[HomeSection]:
        if len(value) != len(set(value)):
            raise ValueError("Each Home section can appear at most once.")
        return value

    @field_validator("plex_server_url")
    @classmethod
    def _validate_plex_server_url(cls, value: str) -> str:
        clean = value.strip().rstrip("/")
        if not clean.startswith(("http://", "https://")) or len(clean) > 512:
            raise ValueError("Plex server URL must be an HTTP or HTTPS address.")
        return clean

    @field_validator("assistant_endpoint_url")
    @classmethod
    def _validate_assistant_endpoint_url(cls, value: str) -> str:
        """https:// anywhere or http:// on this computer; empty: the provider's default."""

        from beatneat.domain.assistant import endpoint_problem

        clean = value.strip().rstrip("/")
        problem = endpoint_problem(clean)
        if problem is not None:
            raise ValueError(problem)
        return clean

    @field_validator("ai_evidence_ollama_url")
    @classmethod
    def _validate_ai_evidence_ollama_url(cls, value: str) -> str:
        """0.8.37 part AI: https:// anywhere or http:// on this computer; empty: Ollama's own."""

        from beatneat.domain.assistant import endpoint_problem

        clean = value.strip().rstrip("/")
        problem = endpoint_problem(clean)
        if problem is not None:
            raise ValueError(problem)
        return clean

    @field_validator("ai_evidence_lm_studio_url")
    @classmethod
    def _validate_lm_studio_url(cls, value: str) -> str:
        from beatneat.domain.assistant import local_endpoint_problem

        clean = value.strip().rstrip("/")
        problem = local_endpoint_problem(clean)
        if problem is not None:
            raise ValueError(problem)
        return clean

    @field_validator(
        "ai_research_report_ollama_model",
        "ai_cover_reading_ollama_model",
        "ai_research_report_model",
        "ai_cover_reading_model",
    )
    @classmethod
    def _validate_ai_evidence_model(cls, value: str) -> str:
        from beatneat.domain.assistant import model_name_problem

        clean = value.strip()
        problem = model_name_problem(clean)
        if problem is not None:
            raise ValueError(problem)
        return clean

    @field_validator("assistant_model")
    @classmethod
    def _validate_assistant_model(cls, value: str) -> str:
        from beatneat.domain.assistant import model_name_problem

        clean = value.strip()
        problem = model_name_problem(clean)
        if problem is not None:
            raise ValueError(problem)
        return clean

    @field_validator("musicbrainz_mirror_url")
    @classmethod
    def _validate_musicbrainz_mirror_url(cls, value: str | None) -> str | None:
        """0.7.78: empty is musicbrainz.org; otherwise a LocalMirrorOrigin-valid base URL."""

        if value is None or not value.strip():
            return None
        from beatneat.providers.http import LocalMirrorOrigin

        clean = value.strip().rstrip("/")
        LocalMirrorOrigin.from_url(clean)
        return clean

    @field_validator("plex_library_key")
    @classmethod
    def _validate_plex_library_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if (
            clean
            and len(clean) <= 128
            and all(character.isalnum() or character in "-_" for character in clean)
        ):
            return clean
        raise ValueError("Plex library key is invalid.")

    @field_validator("plex_windows_root", "plex_server_root", "plex_database_folder")
    @classmethod
    def _validate_plex_mapping_root(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if clean and len(clean) <= 4096 and "\x00" not in clean:
            return clean
        raise ValueError("Plex mapping roots must be non-empty bounded paths.")

    @field_validator("automation_token_file", "automation_playback_token_file")
    @classmethod
    def _validate_token_file(cls, value: str | None) -> str | None:
        """0.7.54: an absolute file path (``None``: the default location)."""

        if value is None:
            return None
        clean = value.strip()
        windows_absolute = len(clean) > 2 and clean[1] == ":" and clean[2] in "\\/"
        unc = clean.startswith(("\\\\", "//"))
        if (
            clean
            and len(clean) <= 1024
            and "\x00" not in clean
            and (windows_absolute or unc or clean.startswith("/"))
            and not clean.endswith(("\\", "/"))
        ):
            return clean
        raise ValueError("A token file must be an absolute file path.")


def browser_apply_requires_risk_confirmation(before: UserSettings, after: UserSettings) -> bool:
    """Confirm the choice of No check and each later activation of that choice."""
    return after.browser_review_apply_verification == "no_check" and (
        before.browser_review_apply_verification != "no_check"
        or (
            after.browser_review_mode == "decisions"
            and after.browser_review_apply_enabled
            and (
                before.browser_review_mode != "decisions" or not before.browser_review_apply_enabled
            )
        )
    )
