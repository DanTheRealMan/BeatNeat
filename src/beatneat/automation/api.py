"""Local authenticated HTTP API for BeatNeat automation."""

from __future__ import annotations

import functools
import json
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from contextvars import ContextVar
from inspect import iscoroutinefunction
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import anyio.to_thread
from anyio import CapacityLimiter
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from beatneat import __version__
from beatneat.application.backup_retention import BackupRetentionError
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.application.filename_rename import FilenameRenameError
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.removal_playlists import PlaylistRemovalChoice
from beatneat.application.review_preconditions import ReviewChanged
from beatneat.application.update_check import UpdateCheckError
from beatneat.automation.acoustid_link_contract import (
    ACOUSTID_LINK_INPUT_ERROR,
    ACOUSTID_LINK_OPERATIONS,
    AcoustIdLinkRequest,
    AcoustIdLinkStartRequest,
)
from beatneat.automation.genre_history_http import add_genre_history_routes
from beatneat.automation.inbox_operations import add_inbox_routes
from beatneat.automation.media_server_operations import MAX_REFRESH_RECEIPTS
from beatneat.automation.moved_folder_operations import add_moved_folder_routes
from beatneat.automation.playlist_add_operations import add_routes as add_playlist_songs_routes
from beatneat.automation.playlist_arrange_http import add_playlist_arrange_routes
from beatneat.automation.playlist_check_http import add_playlist_check_routes
from beatneat.automation.playlist_export_operations import add_playlist_export_routes
from beatneat.automation.playlist_nightly_operations import add_playlist_nightly_routes
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.album_details import AlbumDetailsExecuteRequest, AlbumDetailsPreviewRequest
from beatneat.domain.credential_test import (
    CREDENTIAL_TEST_INPUT_ERROR,
    CREDENTIAL_TEST_OPERATION,
    CredentialTestRequest,
    CredentialTestResult,
)
from beatneat.domain.garbled_letters import (
    LetterBatchRequest,
    LetterExecuteRequest,
)
from beatneat.domain.leveling_preview import LevelingPreview
from beatneat.domain.local_lyrics import (
    ConfirmLyricsRequest,
    CopyLyricsRequest,
    KeepLyricsRequest,
    LocalLyricsTrack,
    UndoLyricsRequest,
)
from beatneat.domain.mood_review import (
    MoodReadingsQuery,
    MoodReviewConfirmation,
    MoodReviewList,
    MoodReviewTrack,
    TagBatchWritesQuery,
)
from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput
from beatneat.domain.rename_batch_requests import (
    RenameBatchExecuteRequest,
    RenameBatchItemsRequest,
    RenameBatchPreviewRequest,
)
from beatneat.domain.representative_cover import RepresentativeKind
from beatneat.domain.sound_requests import (
    SoundCopiesRequest,
    SoundPreviewRequest,
    SoundRecipeInput,
    SoundRowsRequest,
    SoundUndoRequest,
)
from beatneat.domain.split_album_requests import (
    SplitAlbumExecuteRequest,
    SplitAlbumFindRequest,
    SplitAlbumPreviewRequest,
    SplitAlbumUndoRequest,
)
from beatneat.domain.tempo_key_choice import ExistingValue, MeasuredTag
from beatneat.domain.track_list import TrackListPreviewRequest
from beatneat.installation_guard import (
    InstallationChangedError,
    check_installation_admission,
)

from .access import ApiTokens, scope_allows_operation, scope_allows_route
from .activity import ActivityRegistry
from .approval_batch import ApprovalBatchPreview, ApprovalBatchRecord
from .argument_requests import GENERIC_ROUTE, request_checker
from .argument_rules import ARGUMENT_STATUS, ArgumentRefused, call_value, required_value_message
from .artist_alphabet_operations import AlphabetLookupRequest
from .audio_leveling_operations import LevelingRequest
from .browser_review.broker import native_request_refusal
from .conductor_research import ConductorResearchRequest
from .desktop_server import DESKTOP_WRITER_HEADER, PREVIOUS_WRITER_HEADER, held_server_binding
from .desktop_versions import COMPATIBLE_READS, DESKTOP_VERSION_HEADER, version_refusal
from .format_conversion_operations import FormatConversionRequest
from .interface_map import route_operation
from .lanes import LaneUnavailableError
from .lyrics_batch import (
    LYRICS_LOOKUP,
    LyricsBatchConfirmation,
    LyricsBatchScope,
    LyricsBatchTarget,
)
from .musicbrainz_recheck_runs import RECHECK_START, RECHECK_STATUS, RecheckScope
from .plugin_runs import PLUGIN_RESULTS, PLUGIN_RUN, PluginRunScope
from .release_fill import PREVIEW as RELEASE_FILL_PREVIEW
from .release_fill import ReleasePreviewRequest
from .saved_views_operations import (
    DeleteSavedViewRequest,
    ExportSavedViewRequest,
    ListSavedViewsRequest,
    ReadSavedViewRequest,
    SaveSavedViewRequest,
)
from .selection_request import SelectionRequest
from .service import AutomationService, _provider_recovery_arguments
from .sound_operations import SoundRequest
from .standing_decision_contract import StandingBatchPreview, StandingBatchRecord
from .tag_editor import (
    TAG_APPLY,
    TAG_INSPECT,
    TAG_NAMES_PREVIEW,
    TAG_PREVIEW,
    LetterRepairChanged,
    TagApplyRequest,
    TagBatchRequest,
    TagInspectRequest,
    TagNamesPreviewRequest,
)
from .tag_editor_batches import (
    TAG_BATCH_APPLY,
    TAG_BATCH_ITEMS,
    TAG_BATCH_PREVIEW,
    TAG_UNDO,
    TagBatchApplyRequest,
    TagBatchItemsRequest,
    TagBatchPreviewRequest,
    TagUndoRequest,
)
from .tag_import import TAG_IMPORT_PREVIEW, TagImportPreviewRequest
from .tempo_key_batch import TempoKeyScope
from .transaction_refusals import (
    TRANSACTION_ERRORS,
    TRANSACTION_REFUSAL_STATUS,
    media_write_error_detail,
    transaction_refusal_detail,
)
from .writer_readiness import WriterExitingError


class DrainRequest(BaseModel):
    """``system.drain``."""

    model_config = ConfigDict(extra="forbid")
    exit_when_drained: bool = True
    wait_seconds: float = Field(default=0.0, ge=0.0, le=86_400.0)
    reason: str | None = Field(default=None, max_length=500)
    # 0.7.78: stop every operation run at its next safe boundary (paused, resumable).
    stop_runs: bool = False


class TakeWritingRequest(BaseModel):
    """``system.take_writing`` (0.8.59)."""

    model_config = ConfigDict(extra="forbid")
    wait_seconds: float = Field(default=0.0, ge=0.0, le=60.0)


class RunSubmitRequest(BaseModel):
    """``operations.runs.submit``: an operation and its own arguments."""

    model_config = ConfigDict(extra="forbid")
    operation: str = Field(min_length=3, max_length=128)
    arguments: dict[str, Any] | None = None


class DesktopReviewRunRequest(RunSubmitRequest):
    """A run on the same writer acquisition that the desktop preview contacted."""

    writer_acquisition: int = Field(ge=0, strict=True)


class RunResumeRequest(BaseModel):
    """``operations.runs.resume``: arguments overriding the stored ones."""

    model_config = ConfigDict(extra="forbid")
    arguments: dict[str, Any] | None = None


class ReviewApproveAllRequest(BaseModel):
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class RootRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: Path
    recursive: bool = True


# Plugins that propose: system.plugins.* (automation/plugin_operations.py).
_PLUGIN_ID_PATTERN = r"^[a-z][a-z0-9-]*$"
_CONFIRMATION_PATTERN = r"^[0-9a-f]{64}$"


class PluginIdRequest(BaseModel):
    """One installed plugin by its id."""

    model_config = ConfigDict(extra="forbid")
    plugin_id: str = Field(min_length=1, max_length=48, pattern=_PLUGIN_ID_PATTERN)


class PluginInstallPreviewRequest(BaseModel):
    """``system.plugins.install.preview``: a package and, optionally, the grants to tick."""

    model_config = ConfigDict(extra="forbid")
    package_path: str = Field(min_length=1, max_length=4096)
    grants: list[str] | None = Field(default=None, max_length=64)


class PluginInstallExecuteRequest(PluginInstallPreviewRequest):
    """``system.plugins.install.execute``: the preview's arguments and its confirmation."""

    confirmation_id: str = Field(pattern=_CONFIRMATION_PATTERN)


class PluginUpdatePreviewRequest(PluginInstallPreviewRequest):
    """``system.plugins.update.preview``: the installed plugin and its newer package."""

    plugin_id: str = Field(min_length=1, max_length=48, pattern=_PLUGIN_ID_PATTERN)


class PluginUpdateExecuteRequest(PluginUpdatePreviewRequest):
    """``system.plugins.update.execute``."""

    confirmation_id: str = Field(pattern=_CONFIRMATION_PATTERN)


class PluginPermissionsPreviewRequest(PluginIdRequest):
    """``system.plugins.permissions.preview``: the complete set of grants wanted."""

    grants: list[str] = Field(max_length=64)


class PluginPermissionsSetRequest(PluginPermissionsPreviewRequest):
    """``system.plugins.permissions.set``: a grant needs its preview's confirmation."""

    confirmation_id: str | None = Field(default=None, pattern=_CONFIRMATION_PATTERN)


class PluginRemoveExecuteRequest(PluginIdRequest):
    """``system.plugins.remove.execute``."""

    confirmation_id: str = Field(pattern=_CONFIRMATION_PATTERN)


class PluginSandboxRemoveRequest(BaseModel):
    """``system.plugins.sandbox.remove``: the preview's confirmation."""

    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(pattern=_CONFIRMATION_PATTERN)


_WRITE_NOW_HELP = (
    "Only with explicit permission to lose the plays of songs whose move Navidrome hasn't "
    "read. Preview again with this choice and use its new confirmation ID."
)


class BulkApplyRequest(BaseModel):
    """``review.apply.bulk_preview``: two or more approved selections."""

    model_config = ConfigDict(extra="forbid")
    selections: list[dict[str, str]] = Field(min_length=2)
    use_history: bool = Field(default=False, strict=True)
    navidrome_write_now: bool = Field(default=False, strict=True, description=_WRITE_NOW_HELP)


class BulkApplyExecuteRequest(BulkApplyRequest):
    """``review.apply.bulk_execute``: the previewed selections and the bulk plan id."""

    confirmation_id: str = Field(min_length=1, max_length=128)
    source_removal_confirmation_id: str | None = Field(default=None, max_length=128)
    playlist_exception_confirmation_id: str | None = Field(default=None, max_length=128)
    # 0.8.65 review: the preview's saved covers this Apply may write.
    saved_cover_decisions: list[str] | None = None
    # 0.8.65 verification: the preview's saved covers Keep this cover withdrew at the click.
    withdraw_saved_cover_decisions: list[str] | None = None
    # 0.8.67: what happens to the files when Navidrome hasn't read their new tags.
    navidrome_unread: Literal["leave", "move"] | None = None


class AlbumReviewPathRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: Path


class AlbumReviewRequest(AlbumReviewPathRequest):
    review_id: str = Field(min_length=1, max_length=128)


class AlbumApplyPreviewRequest(AlbumReviewRequest):
    navidrome_write_now: bool = Field(default=False, strict=True, description=_WRITE_NOW_HELP)


class AlbumApplyRequest(AlbumApplyPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)
    source_removal_confirmation_id: str | None = Field(default=None, max_length=128)
    playlist_exception_confirmation_id: str | None = Field(default=None, max_length=128)


class ReviewRejectRequest(BaseModel):
    """``review.reject`` (its own model; the approve model's locks are not accepted)."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    candidate_id: str = Field(min_length=1, max_length=128)
    reason: str | None = Field(default=None, max_length=500)
    # 0.8.62 (T0913): refuse with review_changed when the row changed since it was shown.
    precondition: str | None = Field(default=None, max_length=64)


class ReviewRejectBatchSelection(BaseModel):
    """One proposal of ``review.reject.batch``."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    candidate_id: str = Field(min_length=1, max_length=128)
    precondition: str | None = Field(default=None, max_length=64)


class ReviewRejectBatchRequest(BaseModel):
    """``review.reject.batch`` (0.8.62): Keep selected as is, in one transaction."""

    model_config = ConfigDict(extra="forbid")
    selections: list[ReviewRejectBatchSelection] = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=500)


class ReviewQueuePageRequest(BaseModel):
    """``review.queue.page`` (0.8.62): one keyset page of the Review queue."""

    model_config = ConfigDict(extra="forbid")
    state: Literal["decide", "approved", "applied", "kept", "all"] | None = None
    facets: list[str] | None = Field(default=None, max_length=40)
    search: str | None = Field(default=None, max_length=700)
    sort: Literal["queue", "file", "artist", "title", "album", "confidence"] | None = None
    descending: bool = False
    cursor: str | None = Field(default=None, max_length=2048)
    limit: int = Field(default=50, ge=1, le=100)
    include_counts: bool = False


class ReviewBrowserLaunchRequest(BaseModel):
    """The native launch broker of Review in a browser (0.8.62)."""

    model_config = ConfigDict(extra="forbid")
    family: Literal["ipv4", "ipv6"] = "ipv4"
    desktop_apply: bool = False
    hello_available: bool = False


class ReviewDecisionRequest(BaseModel):
    """``review.approve`` (``reason`` is the reject model's)."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    candidate_id: str = Field(min_length=1, max_length=128)
    lock_filename: bool = False
    lock_title: bool = False
    lock_artist: bool = False
    lock_album: bool = False
    lock_date: bool = False
    lock_genre: bool = False
    lock_composer: bool = False
    lock_producer: bool = False
    lock_publisher: bool = False
    lock_album_artist: bool = False
    lock_track: bool = False
    lock_disc: bool = False
    keep_genres: list[str] | None = Field(default=None, max_length=64)
    date_choice: str | None = Field(default=None, min_length=1, max_length=64)
    precondition: str | None = Field(default=None, max_length=64)
    # 0.8.65 review: the cover chosen with the approval, and an approval keeping the file's.
    cover: dict[str, Any] | None = None
    keep_current_cover: bool = False
    # 0.8.65 verification: the address of the chosen cover still being downloaded.
    pending_cover_url: str | None = Field(default=None, max_length=4096)


class ApproveAsIsRequest(BaseModel):
    """``review.approve_as_is`` (0.8.65 verification): one track, or several."""

    model_config = ConfigDict(extra="forbid")
    selections: list[dict[str, str]] = Field(min_length=1)


class SavedCoverSaveRequest(BaseModel):
    """``review.saved_covers.save`` (0.8.65 review)."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    candidate_id: str = Field(min_length=1, max_length=128)
    cover: dict[str, Any]


class ReviewApproveValuesRequest(BaseModel):
    """Explicit reviewer-supplied values; omitted fields keep the current file values."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    evidence_note: str = Field(min_length=1, max_length=500)
    title: str | None = Field(default=None, min_length=1, max_length=4096)
    artist: str | None = Field(default=None, min_length=1, max_length=4096)
    album: str | None = Field(default=None, min_length=1, max_length=4096)
    album_artist: str | None = Field(default=None, min_length=1, max_length=4096)
    date: str | None = Field(default=None, pattern=r"^\d{4}(-\d{2}(-\d{2})?)?$")
    genre: str | None = Field(default=None, min_length=1, max_length=1024)
    composer: str | None = Field(default=None, min_length=1, max_length=4096)
    producer: str | None = Field(default=None, min_length=1, max_length=4096)
    publisher: str | None = Field(default=None, min_length=1, max_length=4096)
    track_number: int | None = Field(default=None, ge=1, le=9999)
    track_total: int | None = Field(default=None, ge=1, le=9999)
    disc_number: int | None = Field(default=None, ge=1, le=9999)
    disc_total: int | None = Field(default=None, ge=1, le=9999)
    lock_filename: bool = False
    lock_title: bool = False
    lock_artist: bool = False
    lock_album: bool = False
    lock_date: bool = False
    lock_genre: bool = False
    lock_composer: bool = False
    lock_album_artist: bool = False
    lock_track: bool = False
    lock_disc: bool = False
    # 0.7.19: keep this researched candidate's MusicBrainz release context (artwork discovery).
    release_candidate_id: str | None = Field(default=None, min_length=1, max_length=64)
    bind_proposal: bool = False
    # 0.7.96 part B: the fields the approval clears (date, genre, track, disc).
    clear: list[str] | None = Field(default=None, min_length=1, max_length=4)


DecisionKind = Literal["keep", "hold", "values", "candidate", "reject", "cover"]
DecisionStatus = Literal["active", "stale", "superseded", "revoked"]


class ReviewUnapproveRequest(BaseModel):
    """``review.unapprove``: withdraw an approval that has not been applied."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    approval_id: str | None = None
    precondition: str | None = Field(default=None, max_length=64)


class ReviewKeepRequest(BaseModel):
    """``review.keep``: the track's current tags are right."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    note: str = Field(min_length=1, max_length=500)


class ReviewerDecisionRecordRequest(BaseModel):
    """``review.decisions.record``: one durable reviewer decision."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    kind: DecisionKind
    note: str = Field(min_length=1, max_length=500)
    # MusicBrainz ids (UUIDs): candidate and reject name the release; values may.
    release_id: str | None = Field(default=None, min_length=32, max_length=36)
    recording_id: str | None = Field(default=None, min_length=32, max_length=36)
    # values: review.approve_values's fields (title, artist, album, album_artist, date, genre,
    # composer, track_number, track_total, disc_number, disc_total).
    values: dict[str, Any] | None = None
    # candidate: filename, title, artist, album, date, genre, composer, producer, publisher;
    # values: filename, title, artist, album, date, genre, composer.
    locks: list[str] | None = Field(default=None, max_length=9)
    # cover: an artwork choice named by image_url and sha256, by image_path, or keep_current.
    cover: dict[str, Any] | None = None
    # 0.7.96 part B, values: the fields the decision clears.
    clear: list[str] | None = Field(default=None, min_length=1, max_length=4)


class ReviewerDecisionListRequest(BaseModel):
    """``review.decisions.list`` (read-only)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=1000)
    kinds: list[DecisionKind] | None = None
    statuses: list[DecisionStatus] | None = None
    limit: int = Field(default=100, ge=1, le=1000)
    offset: int = Field(default=0, ge=0)


class ReviewerDecisionRevokeRequest(BaseModel):
    """``review.decisions.revoke``."""

    model_config = ConfigDict(extra="forbid")
    decision_id: str = Field(min_length=36, max_length=36)
    reason: str = Field(min_length=1, max_length=500)


class ReviewerDecisionReconcileRequest(BaseModel):
    """``review.decisions.reconcile``: given paths, or every open decision."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=1000)
    limit: int = Field(default=500, ge=1, le=1000)


class PathsResolveRequest(BaseModel):
    """``library.paths.resolve`` (read-only): current or former paths."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=1000)


class AcoustIdContributionPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=32767)


class AcoustIdContributionExecuteRequest(AcoustIdContributionPreviewRequest):
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class MediaServerRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_ids: list[str] = Field(min_length=1, max_length=MAX_REFRESH_RECEIPTS)
    folder: str | None = Field(default=None, min_length=1, max_length=32767)


class MediaServerWaitingPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    follow_up_ids: list[str] | None = Field(default=None, max_length=1000)
    # Without a server name, preview every program with waiting changes.
    server: Literal["jriver", "kodi"] | None = None


class KodiCleanPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device: str | None = Field(default=None, min_length=1, max_length=64)
    every_song: bool = Field(default=False, strict=True)


class KodiAlbumCoverCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device: str = Field(min_length=1, max_length=64)


class KodiAlbumCoverPreviewRequest(KodiAlbumCoverCheckRequest):
    path: str = Field(min_length=1, max_length=4096)
    replace_existing: bool = Field(default=False, strict=True)


class KodiAlbumCoverExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class KodiAlbumCoverUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class KodiAlbumCoverGroupRequest(KodiAlbumCoverCheckRequest):
    paths: list[str] = Field(min_length=1)


class KodiAlbumCoverGroupUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    group_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class KodiAlbumCoverScanRequest(KodiAlbumCoverCheckRequest):
    operation_ids: list[str] = Field(min_length=1)


class KodiPlaylistCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device: str = Field(min_length=1, max_length=64)


class KodiPlaylistRepairRequest(KodiPlaylistCheckRequest):
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class KodiConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(min_length=32, max_length=32)


class KodiCleanRequest(KodiConfirmationRequest):
    deleted_folders: list[str] | None = None


class KodiCoversPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folder: str = Field(min_length=1, max_length=32767)
    device: str | None = Field(default=None, min_length=1, max_length=64)


class MediaServerWaitingSendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(min_length=32, max_length=32)


class MediaServerFollowUpUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


class JRiverPlaylistRepairPreviewRequest(BaseModel):
    """0.8.64: optional JRiver playlist IDs."""

    model_config = ConfigDict(extra="forbid")
    playlist_ids: list[int] | None = Field(default=None, max_length=1_000)
    # Every past removal again; by default only the removals since the last repair.
    all_removals: bool = False


class JRiverPlaylistRepairExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(min_length=32, max_length=32)
    playlist_ids: list[int] | None = Field(default=None, max_length=1_000)
    all_removals: bool = False


class ArtistImagesDiscoverRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=4096)
    include_wikimedia: bool = False


class ArtistImagesThumbnailRequest(ArtistImagesDiscoverRequest):
    selection_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class ArtistImagesPreviewRequest(ArtistImagesThumbnailRequest):
    destination: Literal["folder", "navidrome", "kodi", "plex"]
    replace_existing: bool = False
    personal_use_confirmed: bool = False


class ArtistImagesExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class ArtistImagesUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class PlexNfoAuditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=4096)
    kind: Literal["artist", "album"]


class PlexNfoPreviewRequest(PlexNfoAuditRequest):
    replace_existing: bool = False


class PlexNfoExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class PlexNfoUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class PlexNfoCheckRequest(PlexNfoUndoRequest):
    pass


class TempoKeyMeasureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1)
    compare_tags: bool = False


class TempoKeyPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1)
    expected_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class TempoKeyExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1)
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class TempoKeyBatchScopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: TempoKeyScope


class TempoKeyBatchResultsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(min_length=1)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=256)
    suggestions_only: bool = False


class TempoKeyBatchPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(min_length=1)
    paths: list[str] = Field(min_length=1)
    tags: list[MeasuredTag] | None = Field(default=None, min_length=1)
    existing: ExistingValue | None = None


class MoodBatchPreviewRequest(BaseModel):
    """``library.mood.batch.preview``: from the saved readings, or from one measurement."""

    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=1, max_length=64)
    paths: list[str] = Field(min_length=1)


class TagBatchUndoRequest(BaseModel):
    """``library.mood.batch.undo`` and ``library.tempo_key.batch.undo``: the run that wrote the
    tags, or some of its receipts."""

    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=1, max_length=64)
    operation_ids: list[str] | None = Field(default=None, min_length=1)


class TempoKeyBatchExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class SettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: dict[str, object]


class NamedSettingsProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)


class NamedSettingsProfileLoadRequest(NamedSettingsProfileRequest):
    confirmation_id: str = Field(min_length=64, max_length=64)


class RecoveryLimitRequest(BaseModel):
    """``settings.recovery_limit``."""

    model_config = ConfigDict(extra="forbid")
    changes: dict[str, object] | None = None
    refresh: bool = False


class TryRulesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    record_ids: list[int]
    changes: dict[str, object] | None = None


class SettingsConflictsRequest(BaseModel):
    """``settings.conflicts`` of settings not yet saved."""

    model_config = ConfigDict(extra="forbid")
    changes: dict[str, object] | None = None


class OperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    arguments: dict[str, Any] = Field(default_factory=dict)


class RecoveryReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_ids: list[str] = Field(min_length=1, max_length=256)


class KeepAlbumMovePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class KeepAlbumMoveRequest(KeepAlbumMovePreviewRequest):
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    note: str = Field(default="", max_length=500)


class RecoveryResolveRequest(BaseModel):
    """0.8.61: ``history.recovery_attention.resolve``: the entry and its check's token."""

    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=1, max_length=64)
    facts_token: str = Field(min_length=1, max_length=64)


class FileRecoveryRetryRequest(BaseModel):
    """The single waiting operation chosen on Home."""

    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class SidecarSettlementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class SidecarSettlementExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    choice: Literal["keep", "restore"]


class RecoveryResolveUndoRequest(BaseModel):
    """0.8.61: ``history.recovery_attention.resolve.undo``: the marked entry."""

    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=1, max_length=64)


class SelectedFilesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1)


class PathsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=256)


class TruncatedFrameRepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1)
    preview_id: str = Field(min_length=1, max_length=128)


class LosslessCandidatesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roots: list[Path] | None = Field(default=None, min_length=1, max_length=16)
    limit: int = Field(default=1_000, ge=1, le=10_000)
    recursive: bool = True


class LevelingScopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: LevelingRequest


class LevelingPreviewRequest(LevelingPreview):
    measurement_run_id: str = Field(min_length=32, max_length=32)


class LevelingExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(min_length=64, max_length=64)


class LevelingUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


class SoundPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: SoundRequest


class SoundCheckRequest(SoundPlanRequest):
    readings_from: str | None = Field(default=None, min_length=1, max_length=64)


class SoundRecipeSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipe: SoundRecipeInput


class SoundRecipeDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipe_id: str = Field(min_length=1, max_length=64)


class FormatConversionPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: FormatConversionRequest


class FormatConversionExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(min_length=64, max_length=64)
    playlist_exception_confirmation_id: str | None = Field(default=None, max_length=128)


class LosslessConversionPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=256)


class LosslessConversionRequest(LosslessConversionPreviewRequest):
    confirmation_id: str | None = Field(default=None, min_length=1, max_length=128)
    playlist_exception_confirmation_id: str | None = Field(default=None, max_length=128)


class LosslessUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


class AudioRepairUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=1, max_length=128)


class LibraryProcessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1)
    # v0.7.3: wait through a shared provider cooldown instead of deferring the rest.
    wait_for_provider_recovery: bool = True
    provider_recovery_seconds: float = Field(default=300.0, ge=0, le=1800)


class ProviderRetryRunRequest(BaseModel):
    """``library.provider_retries.run_due``'s optional body: the files to drain."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=256)


class PlexPlaysReadRequest(BaseModel):
    """0.8.64: ``plex.plays.read``'s optional body: ``again`` for Read all plays again."""

    model_config = ConfigDict(extra="forbid")
    again: bool = False


class ProviderRetryPruneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(min_length=1, max_length=128)


class SourceRecoveryReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=1_000)


class FullAutoPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1)
    naming_template: str | None = Field(default=None, min_length=1, max_length=500)
    path_update_mode: Literal["standardized", "keep_current"] | None = None
    # Reviewed covers: path -> {"provider_key", "image_id"} (optionally with the reviewed
    # "image_url" and its "sha256", 0.7.19), a reviewer-chosen {"image_path"} or {"image_url"}
    # (0.7.52, optionally with "sha256"; "image_url" also with "provider_key") or
    # {"keep_current": true}. Since 0.7.64 a reviewed cover is embedded on a kept album with a
    # cover too, and one that is not embedded is reported (artwork_choice_not_applied).
    artwork_choices: dict[str, dict[str, Any]] | None = Field(default=None)


class FullAutoRequest(FullAutoPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


def _artwork_choices_kwargs(request: FullAutoPreviewRequest) -> dict[str, Any]:
    return {} if request.artwork_choices is None else {"artwork_choices": request.artwork_choices}


class FullAutoPlanRequest(BaseModel):
    """``library.full_auto.plan``: Full Auto's dry-run plan, written nowhere."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1)
    naming_template: str | None = Field(default=None, min_length=1, max_length=500)
    path_update_mode: Literal["standardized", "keep_current"] | None = None
    artwork_choices: dict[str, dict[str, Any]] | None = Field(default=None)


class TranchePreviewRequest(BaseModel):
    """``library.tranche.preview``: a reviewed tranche's decisions document."""

    model_config = ConfigDict(extra="forbid")
    # Each item: path, decision (automatic, candidate, values, keep, hold) and, as the decision
    # needs them, release_id or candidate_id, recording_id, values, locks, note, cover, sha256,
    # pilot, label (see docs/automation/full-auto.md, tranche jobs).
    items: list[dict[str, Any]] = Field(min_length=1, max_length=2000)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    # 0.7.93: plan the writes with the standing refusals taken in again.
    retry_refused: bool = False


class TrancheExecuteRequest(BaseModel):
    """``library.tranche.execute``: a new job (items, confirmation_id) or a resume (tranche_id)."""

    model_config = ConfigDict(extra="forbid")
    items: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=2000)
    confirmation_id: str | None = Field(default=None, max_length=128)
    tranche_id: str | None = Field(default=None, min_length=32, max_length=32)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    continue_after_gate: bool = False
    stop_after_pilot: bool = False
    retry_refused: bool = False


class TrancheGetRequest(BaseModel):
    """``library.tranche.get`` (read-only)."""

    model_config = ConfigDict(extra="forbid")
    tranche_id: str = Field(min_length=32, max_length=32)
    items_offset: int = Field(default=0, ge=0)
    items_limit: int = Field(default=100, ge=1, le=1000)
    state: Literal["pending", "recorded", "written", "not_written", "failed", "skipped"] | None = (
        None
    )


class TrancheListRequest(BaseModel):
    """``library.tranche.list`` (read-only)."""

    model_config = ConfigDict(extra="forbid")
    status: Literal["ready", "running", "paused", "gate_failed", "completed", "failed"] | None = (
        None
    )
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)


class TrancheAccuracyRequest(BaseModel):
    """``library.tranche.accuracy`` (read-only)."""

    model_config = ConfigDict(extra="forbid")
    tranche_id: str = Field(min_length=32, max_length=32)
    plan: dict[str, Any] | None = None
    plan_run_id: str | None = Field(default=None, min_length=1, max_length=64)
    limit: int = Field(default=200, ge=1, le=1000)


class RulingImpactPreviewRequest(BaseModel):
    """``library.ruling_impact.preview`` (read-only)."""

    model_config = ConfigDict(extra="forbid")
    setting: str | None = Field(default=None, min_length=1, max_length=120)
    value: Any = None
    question: str | None = Field(default=None, min_length=1, max_length=200)
    decided_by: str | None = Field(default=None, min_length=1, max_length=1_000)
    limit: int = Field(default=500, ge=1, le=5_000)


class FullAutoItemUndoPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metadata_operation_id: str | None = Field(default=None, max_length=128)
    filename_operation_id: str | None = Field(default=None, max_length=128)
    artwork_operation_ids: list[str] = Field(default_factory=list, max_length=256)


class FullAutoItemUndoRequest(FullAutoItemUndoPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


class FullAutoAlbumUndoPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    group_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class FullAutoAlbumUndoRequest(FullAutoAlbumUndoPreviewRequest):
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class FilenameRenamePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=256)
    # 0.8.x (unreleased): rename only the files whose current path is too long to write.
    over_long_only: bool = False
    # 0.9.2: whether an album's other files move along in this rename (None: as the setting says).
    move_folder_rest: bool | Literal["own"] | None = None


class FilenameRenameRequest(FilenameRenamePreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)
    playlist_exception_confirmation_id: str | None = Field(default=None, max_length=128)
    navidrome_unread: Literal["leave", "move"] | None = None


class LibraryDeletePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1)
    playlist_removal_choice: PlaylistRemovalChoice | None = None


class LibraryDeleteRequest(LibraryDeletePreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)
    playlist_exception_confirmation_id: str | None = Field(default=None, max_length=128)
    # 0.7.45: removed file -> the file that keeps its place in Plex playlists.
    successor_paths: dict[Path, Path] | None = Field(default=None, max_length=256)


class ScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roots: list[Path] = Field(default_factory=list, max_length=64)
    selected_files: list[Path] = Field(default_factory=list, max_length=256)
    recursive: bool = True


class LyricsPreviewRequest(BaseModel):
    path: Path


class LyricsExecuteRequest(LyricsPreviewRequest):
    confirmation_id: str


class LyricsBatchLookupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: LyricsBatchScope


class MusicBrainzRecheckStartRequest(BaseModel):
    """0.8.61: the tracks Check matched tracks against MusicBrainz looks at."""

    model_config = ConfigDict(extra="forbid")
    scope: RecheckScope


class PluginRunStartRequest(BaseModel):
    """0.8.62 (plugins that propose, phase 5 part 2): a plugin contribution over tracks."""

    model_config = ConfigDict(extra="forbid")
    plugin_id: str = Field(min_length=1, max_length=48)
    contribution: str = Field(min_length=1, max_length=48)
    scope: PluginRunScope
    options: dict[str, Any] | None = None


class PluginRunResultsRequest(BaseModel):
    """0.8.62: a plugin run and a page of what it found."""

    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(min_length=1, max_length=64)
    kind: Literal["finding", "evidence"] | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=256)


class MusicBrainzRecheckStatusRequest(BaseModel):
    """0.8.61: the latest check (or ``run_id``) and a page of its tracks."""

    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=1, max_length=64)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=256)
    proposed_only: bool = False
    include_library: bool = True


class ApplyPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: Path
    candidate_id: str = Field(min_length=1, max_length=128)
    lock_filename: bool = False
    lock_title: bool = False
    lock_artist: bool = False
    lock_album: bool = False
    navidrome_write_now: bool = Field(default=False, strict=True, description=_WRITE_NOW_HELP)


class ApplyRequest(ApplyPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)
    source_removal_confirmation_id: str | None = Field(default=None, max_length=128)
    playlist_exception_confirmation_id: str | None = Field(default=None, max_length=128)
    # 0.8.65 review: the preview's saved covers this Apply may write.
    saved_cover_decisions: list[str] | None = Field(default=None, max_length=256)
    withdraw_saved_cover_decisions: list[str] | None = Field(default=None, max_length=256)
    # 0.8.67: what happens to the files when Navidrome hasn't read their new tags.
    navidrome_unread: Literal["leave", "move"] | None = None


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: Path
    export_format: Literal["csv", "json", "m3u8"]
    path_privacy: Literal["filename", "relative", "absolute"] = "filename"
    relative_root: Path | None = None
    replace_existing: bool = False


class DuplicateRecyclePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fingerprint_digest: str = Field(min_length=64, max_length=64)
    path: Path
    playlist_removal_choice: PlaylistRemovalChoice | None = None


class DuplicateRecycleRequest(DuplicateRecyclePreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)
    playlist_exception_confirmation_id: str | None = Field(default=None, max_length=128)
    # 0.7.45: the file that takes the removed copy's Plex playlist entries.
    playlist_successor: Path | None = None


class AutoDeduplicatePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=100, ge=1, le=100)


class AutoDeduplicateRequest(AutoDeduplicatePreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


class ArtworkReviewerValues(BaseModel):
    """A values row's album, named instead of a Review candidate."""

    model_config = ConfigDict(extra="forbid")
    album: str = Field(min_length=1, max_length=500)
    album_artist: str | None = Field(default=None, max_length=500)
    artist: str | None = Field(default=None, max_length=500)
    title: str | None = Field(default=None, max_length=500)
    date: str | None = Field(default=None, pattern=r"^\d{4}(-\d{2}(-\d{2})?)?$")


class AlbumCoversRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1)


class ArtworkDiscoverRequest(BaseModel):
    """``artwork.discover`` (its own model; the embed fields are not accepted)."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    # 0.7.70: a candidate_id, or reviewer_values (a values row's album).
    candidate_id: str | None = Field(default=None, min_length=1, max_length=128)
    # 0.7.65: always ask the Discogs releases the exact MusicBrainz releases link for their
    # images; null takes the setting artwork_include_linked_discogs.
    include_linked_discogs: bool | None = None
    reviewer_values: ArtworkReviewerValues | None = None


def _reviewer_values(values: ArtworkReviewerValues | None) -> dict[str, Any] | None:
    return None if values is None else values.model_dump(exclude_none=True)


class _ArtworkEmbedCover(BaseModel):
    """The track, candidate, scope and cover an ``artwork.embed`` request names (the preview and the
    execute each add their own fields; discovery's include_linked_discogs is not accepted)."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    candidate_id: str = Field(min_length=1, max_length=128)
    image_id: int | None = Field(default=None, ge=0)
    provider_key: str | None = Field(default=None, min_length=1, max_length=64)
    # 0.7.21: "exact" binds only ``path``; the default "cohort" binds the same-album cohort.
    scope: Literal["cohort", "exact"] = "cohort"
    # 0.7.52: a reviewer-chosen cover instead of a discovered one: a local or UNC JPEG/PNG file,
    # or an HTTPS image on the Cover Art Archive, Apple, Deezer or Discogs image hosts (with an
    # optional provider_key). sha256 optionally pins the file's (or the download's) content.
    image_path: str | None = Field(default=None, min_length=1, max_length=32_767)
    image_url: str | None = Field(default=None, min_length=1, max_length=2_048)
    sha256: str | None = Field(default=None, min_length=64, max_length=64)


class ArtworkEmbedPreviewRequest(_ArtworkEmbedCover):
    """``artwork.embed.preview`` (no confirmation_id)."""

    # 0.7.69 (part B): the viewed image's 64-bit perceptual hash (16 hex digits), with image_url
    # and sha256; a download within the pixel-equivalence tolerance of it is the reviewed cover.
    perceptual_hash: str | None = Field(default=None, min_length=16, max_length=16)


class ArtworkRequest(_ArtworkEmbedCover):
    """``artwork.embed.execute``: the previewed cover and its confirmation (no perceptual_hash,
    which only the preview takes)."""

    confirmation_id: str | None = Field(default=None, max_length=128)


def _artwork_image_kwargs(request: _ArtworkEmbedCover) -> dict[str, Any]:
    """The cover an embed request names; the service validates the combination."""

    return {
        "image_id": request.image_id,
        "provider_key": request.provider_key,
        "image_path": request.image_path,
        "image_url": request.image_url,
        "sha256": request.sha256,
    }


class CoverOnlyPreviewRequest(BaseModel):
    """``artwork.cover_only.preview``: the file, the reviewed cover and the scope."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    image_id: int | None = Field(default=None, ge=0)
    provider_key: str | None = Field(default=None, min_length=1, max_length=64)
    image_path: str | None = Field(default=None, min_length=1, max_length=32_767)
    image_url: str | None = Field(default=None, min_length=1, max_length=2_048)
    sha256: str | None = Field(default=None, min_length=64, max_length=64)
    perceptual_hash: str | None = Field(default=None, min_length=16, max_length=16)
    reviewer_values: ArtworkReviewerValues | None = None
    scope: Literal["exact", "cohort"] = "exact"
    # 0.7.86: a representative cover's kind (an artwork.discover_representative candidate is
    # recognised without it); a cover under the preferred minimum the reviewer accepted.
    representative_kind: RepresentativeKind | None = None
    allow_small: bool | None = None
    replace_larger_existing: bool = False
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=500)
    preserve_capped_original: bool | None = None
    companion_copy_paths: list[Path] = Field(default_factory=list, max_length=32)


class RepresentativeValues(BaseModel):
    """The texts a representative cover represents (each optional, one at least)."""

    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=500)
    artist: str | None = Field(default=None, max_length=500)
    album: str | None = Field(default=None, max_length=500)
    album_artist: str | None = Field(default=None, max_length=500)
    date: str | None = Field(default=None, pattern=r"^\d{4}(-\d{2}(-\d{2})?)?$")


class DiscoverRepresentativeRequest(BaseModel):
    """``artwork.discover_representative``: the file and/or the texts, the kinds."""

    model_config = ConfigDict(extra="forbid")
    path: Path | None = None
    reviewer_values: RepresentativeValues | None = None
    kinds: list[RepresentativeKind] | None = Field(default=None, min_length=1, max_length=5)
    # 0.7.90 (part B): what the generated text cover shows (default: the setting
    # representative_generated_cover_text).
    generated_text: Literal["album_and_artist", "artist_only", "album_only"] | None = None
    # 0.7.96 part B: the keyword-image queries, and the content class weighing
    # same-name acts.
    keywords: list[str] | None = Field(default=None, min_length=1, max_length=4)
    content_class: (
        Literal[
            "music",
            "clip",
            "sound_bite",
            "radio_bit",
            "commercial",
            "radio_promo",
            "tv_theme",
            "test_signal",
            "sound_effects",
            "personal",
            "spoken_word",
        ]
        | None
    ) = None


class GeneratedCoverSpecRequest(BaseModel):
    """What a generated text cover shows: the album (or title), the artist, the year."""

    model_config = ConfigDict(extra="forbid")
    album: str = Field(min_length=1, max_length=200)
    artist: str = Field(default="", max_length=200)
    year: str | None = Field(default=None, pattern=r"^\d{4}$")


class GeneratedCoverRenderRequest(BaseModel):
    """``artwork.generated.render``: the cover by its ``mp3gen:`` url or its spec, optionally saved
    to an absolute ``.png`` output_path."""

    model_config = ConfigDict(extra="forbid")
    url: str | None = Field(default=None, min_length=1, max_length=2_048)
    spec: GeneratedCoverSpecRequest | None = None
    output_path: str | None = Field(default=None, min_length=1, max_length=32_767)
    replace_existing: bool = False
    include_data: bool = True


class FingerprintMissingRequest(BaseModel):
    """``library.fingerprint.missing``: the library's missing fingerprints."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    roots: list[Path] | None = Field(default=None, min_length=1, max_length=256)
    skip_folders: list[str] | None = Field(default=None, max_length=64)
    include_failed: bool = False
    limit: int | None = Field(default=None, ge=1)
    count_only: bool = False
    # 0.7.97 part A (P3-10): the stale-fingerprint refresh run.
    deferred_stale: bool = False
    va_first: bool = False
    # 0.8.x (unreleased; part Y): an older engine's failures, once (None: the setting decides).
    retry_outdated: bool | None = None


class LibraryCheckupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checks: list[str] | None = Field(default=None, min_length=1, max_length=32)
    deep: bool = Field(default=False, strict=True)


class CoverageAuditRequest(BaseModel):
    """``library.coverage.audit``: supported files missing from the Library."""

    model_config = ConfigDict(extra="forbid")
    roots: list[Path] | None = Field(default=None, min_length=1, max_length=256)
    recursive: bool = True
    sample_limit: int = Field(default=50, ge=1, le=1_000)
    folder_limit: int = Field(default=200, ge=1, le=5_000)


# 0.8.x (unreleased; part Y): files BeatNeat cannot read.
UnreadableKind = Literal[
    "drm_protected", "audio_all_zero", "not_audio", "mostly_undecodable", "damaged_frames"
]


class UnreadableListRequest(BaseModel):
    """``library.unreadable.list`` (read-only)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=256)
    kinds: list[UnreadableKind] | None = Field(default=None, min_length=1, max_length=5)
    limit: int = Field(default=100, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)
    check_backups: bool = False


class UnreadableRecyclePreviewRequest(BaseModel):
    """``library.unreadable.recycle.preview``."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=256)
    copies: dict[str, str] | None = Field(default=None, max_length=256)
    playlist_removal_choice: PlaylistRemovalChoice | None = None


class UnreadableRecycleExecuteRequest(UnreadableRecyclePreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)
    playlist_exception_confirmation_id: str | None = Field(default=None, max_length=128)


class ContentMismatchAuditRequest(BaseModel):
    """``library.content_mismatch.audit``: another format under a file's name."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    roots: list[Path] | None = Field(default=None, min_length=1, max_length=256)
    limit: int = Field(default=200, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0)
    workers: int = Field(default=8, ge=1, le=16)


class ContentMismatchRenamePreviewRequest(BaseModel):
    """``library.content_mismatch.rename.preview`` (0.8.x, unreleased; part C)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=256)


class ContentMismatchRenameExecuteRequest(ContentMismatchRenamePreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class ContentMismatchRenameUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=1, max_length=128)


class ApprovalDivergenceAuditRequest(BaseModel):
    """``review.approval_divergence.audit`` (0.8.x, unreleased; part C)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    classes: (
        list[Literal["genuine", "legitimate", "punctuation_only", "unclear", "owner_values"]] | None
    ) = Field(default=None, min_length=1, max_length=5)
    limit: int = Field(default=200, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0)


class ApprovalDivergenceReopenPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=500)
    include_unclear: bool = False


class ApprovalDivergenceReopenExecuteRequest(ApprovalDivergenceReopenPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class ApprovalDivergenceReopenUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(min_length=32, max_length=32)


class RolledBackApprovalsPreviewRequest(BaseModel):
    """``review.rolled_back_approvals.preview`` (0.8.63)."""

    model_config = ConfigDict(extra="forbid")
    record_ids: list[int] | None = Field(default=None, min_length=1, max_length=5_000)


class RolledBackApprovalsExecuteRequest(RolledBackApprovalsPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class RolledBackApprovalsUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(min_length=32, max_length=32)


class StoppedBatchUndoPreviewRequest(BaseModel):
    """``review.stopped_batch_undo.preview`` (0.8.65)."""

    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(pattern=r"^([0-9a-f]{32}|activity-[0-9a-f]{64})$")
    # 0.8.67: a paused Undo of a Review group goes on with the songs its preview named.
    group_members: list[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]] | None = Field(
        default=None, min_length=2, max_length=1000
    )


class StoppedBatchUndoExecuteRequest(StoppedBatchUndoPreviewRequest):
    # SHA-256 plus a mask for up to 256 batch files or 1,000 grouped Review writes.
    # The planner checks the exact width for this row and the original batch format.
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{128,314}$")
    with_repairs: bool = False

    @model_validator(mode="after")
    def check_batch_confirmation_length(self) -> Self:
        if not self.operation_id.startswith("activity-") and len(self.confirmation_id) != 128:
            raise ValueError("Expected the confirmation from the Bulk Apply Undo preview.")
        return self


class SavedCoversExecuteRequest(BaseModel):
    """``review.saved_covers.execute`` (0.8.65 review)."""

    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class Mp2InMp3PreviewRequest(BaseModel):
    """``library.mp2_in_mp3.preview``."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=256)


class Mp2InMp3ExecuteRequest(Mp2InMp3PreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class Mp2InMp3UndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversion_ids: list[str] | None = Field(default=None, min_length=1, max_length=1_000)
    run_id: str | None = Field(default=None, min_length=32, max_length=32)


class Mp2InMp3JournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    limit: int = Field(default=200, ge=1, le=5_000)


class RiffWrappedMp3CandidatesRequest(BaseModel):
    """``library.riff_wrapped_mp3.candidates``."""

    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)


class RiffWrappedMp3PreviewRequest(BaseModel):
    """``library.riff_wrapped_mp3.preview``."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=256)


class RiffWrappedMp3ExecuteRequest(RiffWrappedMp3PreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class RiffWrappedMp3UndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repair_ids: list[str] | None = Field(default=None, min_length=1, max_length=1_000)
    run_id: str | None = Field(default=None, min_length=32, max_length=32)


class RiffWrappedMp3JournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    limit: int = Field(default=200, ge=1, le=5_000)


class AudioRepairPreviewRequest(BaseModel):
    """``audio.repair_duration_header.preview`` and ``audio.replace_from_backup.preview`` (0.8.x,
    part D); ``audio.repair_mp4_container.preview`` (0.8.63)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1)


class AudioRepairExecuteRequest(AudioRepairPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class DurationHeaderPreviewRequest(AudioRepairPreviewRequest):
    """Only include paths individually chosen after a missing audio warning."""

    accept_uncertain_gaps: list[Path] | None = Field(default=None, max_length=256)


class DurationHeaderExecuteRequest(DurationHeaderPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class FlacRebuildPreviewRequest(AudioRepairPreviewRequest):
    """``audio.rebuild_flac.preview``: ``accept_possible_loss`` names only songs whose possible
    audio loss the person accepted one by one."""

    accept_possible_loss: list[Path] | None = Field(default=None, max_length=256)


class FlacRebuildExecuteRequest(FlacRebuildPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class RepairFilesPreviewRequest(FlacRebuildPreviewRequest):
    """``audio.repair_files.preview``, with the same ``accept_possible_loss``."""

    paths: list[Path] = Field(min_length=1)
    accept_possible_loss: list[Path] | None = None
    repairs: list[str] | None = Field(default=None, min_length=1, max_length=5)


class RepairFilesExecuteRequest(RepairFilesPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class RepairFilesUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_ids: list[str] = Field(min_length=1)


class AudioTrimRequest(BaseModel):
    """One cut of ``audio.trim.preview`` (``domain/audio_trim.TrimRequest``)."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    size_bytes: int = Field(gt=0)
    modified_time_ns: int = Field(ge=0)
    sample_rate: int = Field(gt=0)
    total_samples: int = Field(gt=0)
    keep_from: int = Field(ge=0)
    keep_to: int = Field(gt=0)
    start_reason: Literal["silence", "previous_song", "next_song"] | None = None
    end_reason: Literal["silence", "previous_song", "next_song"] | None = None


class AudioTrimPreviewRequest(BaseModel):
    """``audio.trim.preview``."""

    model_config = ConfigDict(extra="forbid")
    requests: list[AudioTrimRequest] = Field(min_length=1)


class AudioTrimExecuteRequest(AudioTrimPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class AudioTrimUndoRequest(BaseModel):
    """``audio.trim.undo``."""

    model_config = ConfigDict(extra="forbid")
    repair_ids: list[str] | None = Field(default=None, min_length=1, max_length=1_000)
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    operation_id: str | None = Field(default=None, min_length=32, max_length=32)


class AudioRepairJournalUndoRequest(BaseModel):
    """``audio.lossless_repairs.undo``."""

    model_config = ConfigDict(extra="forbid")
    repair_ids: list[str] | None = Field(default=None, min_length=1, max_length=1_000)
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    operation_id: str | None = Field(default=None, min_length=32, max_length=32)


class AudioRepairJournalRequest(BaseModel):
    """``audio.lossless_repairs.journal``."""

    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    limit: int = Field(default=200, ge=1, le=5_000)
    before: int | None = Field(default=None, ge=1, le=2**63 - 1)


class PlexPostersAuditRequest(BaseModel):
    """``plex.posters.audit``."""

    model_config = ConfigDict(extra="forbid")
    rating_keys: list[str] | None = Field(default=None, min_length=1, max_length=20_000)
    statuses: list[str] | None = Field(default=None, min_length=1, max_length=16)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=500, ge=1, le=5_000)
    report: bool = False
    classify: bool = True


class PlexPostersMisidentifiedAuditRequest(BaseModel):
    """``plex.posters.misidentified.audit``."""

    model_config = ConfigDict(extra="forbid")
    rating_keys: list[str] | None = Field(default=None, min_length=1, max_length=20_000)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=500, ge=1, le=5_000)
    report: bool = False


class PlexPostersRepairPreviewRequest(BaseModel):
    """``plex.posters.repair.preview``."""

    model_config = ConfigDict(extra="forbid")
    rating_keys: list[str] = Field(min_length=1, max_length=500)


class PlexPostersRepairExecuteRequest(PlexPostersRepairPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class PlexPostersRepairUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repair_ids: list[str] | None = Field(default=None, min_length=1, max_length=500)
    run_id: str | None = Field(default=None, min_length=32, max_length=32)


class PlexPostersRepairJournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    limit: int = Field(default=200, ge=1, le=5_000)


class ApprovedContradictionsAuditRequest(BaseModel):
    """``library.approved_contradictions.audit``: approved copies that contradict the decided copy
    of the same recording."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    limit: int = Field(default=500, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0)


class ApprovedPlaceholdersAuditRequest(BaseModel):
    """``library.approved_placeholders.audit``: approved copies carrying placeholder values
    ([Standalone Recordings], an empty album, 1970-01-01)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    limit: int = Field(default=500, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0)


class DeepResearchRequest(BaseModel):
    """``library.deep_research``; ``complete_deferred`` overrides
    ``deep_research_complete_deferred`` for this call (omitted: the setting)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1)
    complete_deferred: bool | None = None


class DeepResearchDeferredRequest(BaseModel):
    """``library.deep_research.deferred``: the rows Deep Research left deferred for a transient
    reason."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    limit: int = Field(default=500, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0)


class AiEvidenceRunRequest(BaseModel):
    """``library.ai_research_report.run`` and ``library.cover_reading.run`` (0.8.37 part AI)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    limit: int | None = Field(default=None, ge=1)
    refresh: bool = False
    count_only: bool = False


class ApprovedContradictionsRewritePreviewRequest(BaseModel):
    """``library.approved_contradictions.rewrite.preview``."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=5_000)
    limit: int = Field(default=500, ge=1, le=5_000)


class ApprovedContradictionsRewriteRequest(ApprovedContradictionsRewritePreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)
    synchronize_plex: bool = True


class SpellingSplitsAuditRequest(BaseModel):
    """``library.spelling_splits.audit``: written files whose album, album artist or artist differs
    from Plex's only by spelling."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    source: Literal["auto", "stored", "live"] = "auto"
    limit: int = Field(default=500, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0)


class SpellingSplitsRewritePreviewRequest(BaseModel):
    """``library.spelling_splits.rewrite.preview``."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=5_000)
    source: Literal["auto", "stored", "live"] = "auto"
    limit: int = Field(default=500, ge=1, le=5_000)


class SpellingSplitsRewriteRequest(SpellingSplitsRewritePreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)
    synchronize_plex: bool = True


class CoverUpgradesListRequest(BaseModel):
    """``artwork.cover_upgrades.list``: all marked covers or the named files."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=2_000)
    limit: int = Field(default=500, ge=1, le=2_000)


class CoverUpgradesCheckRequest(BaseModel):
    """``artwork.cover_upgrades.check``: search marked covers' albums again."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=2_000)
    limit: int = Field(default=32, ge=1, le=64)


class CoverOnlyRequest(BaseModel):
    """``artwork.cover_only.execute``: the previewed file and its confirmation."""

    model_config = ConfigDict(extra="forbid")
    path: Path
    confirmation_id: str | None = Field(default=None, max_length=128)
    synchronize_plex: bool = True


class CoverOnlyBatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=32_767)
    confirmation_id: str = Field(min_length=1, max_length=128)


class CoverOnlyBatchRequest(BaseModel):
    """A set of separately previewed albums for one operation run."""

    model_config = ConfigDict(extra="forbid")
    albums: list[CoverOnlyBatchItem] = Field(min_length=1, max_length=500)
    raise_limits: bool = Field(default=False, strict=True)
    selection_id: str | None = None
    # 0.9.9: omitted, Settings decide; true also updates Plex when Settings leave it alone.
    synchronize_plex: bool | None = None


class CoverRetriesPreviewRequest(BaseModel):
    """Pending cover-only retries, all (paths omitted) or the named files (the preview and the
    dismissal; no confirmation_id)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=10_000)


class CoverRetriesRequest(CoverRetriesPreviewRequest):
    """``artwork.cover_retries.execute``: the previewed retries and their confirmation."""

    confirmation_id: str | None = Field(default=None, max_length=128)
    synchronize_plex: bool = True


class PlexCompareRequest(BaseModel):
    """``plex.compare`` (no confirmation_id, which it never reads)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=1_000_000)


class PlexSyncFiles(PlexCompareRequest):
    """``plex.sync.preview``: the files and the scan scope."""

    scan_roots: list[Path] | None = Field(default=None, min_length=1, max_length=1_000_000)
    scan_required: bool = True


class PlexSyncPreviewRequest(PlexSyncFiles):
    refresh_catalog: bool = False


class PlexSyncScopeRequest(PlexSyncFiles):
    """``plex.sync.execute``: the preview's scope, its confirmation and the fields to sync."""

    confirmation_id: str | None = Field(default=None, max_length=128)
    fields: list[str] | None = Field(default=None, min_length=1, max_length=6)
    leave_out: dict[str, list[str]] | None = Field(default=None, min_length=1, max_length=1_000_000)


def _plex_sync_arguments(request: PlexSyncFiles) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "paths": [str(path) for path in request.paths],
        "scan_required": request.scan_required,
    }
    if isinstance(request, PlexSyncPreviewRequest) and request.refresh_catalog:
        arguments["refresh_catalog"] = True
    fields = getattr(request, "fields", None)
    if fields is not None:
        arguments["fields"] = list(fields)
    if (leave_out := getattr(request, "leave_out", None)) is not None:
        arguments["leave_out"] = leave_out
    if request.scan_roots is not None:
        arguments["scan_roots"] = [str(path) for path in request.scan_roots]
    return arguments


class PlexFollowUpPathsRequest(BaseModel):
    """``plex.followup.keep_artist`` and ``plex.followup.reopen``: files of the follow-up."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=1_000)


class PlexMisfiledRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=100_000)
    roots: list[Path] | None = Field(default=None, min_length=1, max_length=100)
    limit: int = Field(default=1_000, ge=1, le=100_000)


class PlexFolderSyncPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roots: list[Path] = Field(min_length=1, max_length=100)


class PlexFolderSyncRequest(PlexFolderSyncPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)
    leave_out: dict[str, list[str]] | None = Field(default=None, min_length=1, max_length=1_000_000)


class FolderArtAuditRequest(BaseModel):
    """Exact folders (or files), recursive roots, or neither for the whole library."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    roots: list[Path] | None = Field(default=None, min_length=1, max_length=100)
    excluded_roots: list[Path] = Field(default_factory=list, max_length=100)
    classification: Literal["all", "mixed_album", "single_album", "eligible"] = "all"
    limit: int = Field(default=500, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0)


class FolderArtQuarantinePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folders: list[Path] = Field(min_length=1)
    excluded_roots: list[Path] = Field(default_factory=list, max_length=100)


class FolderArtQuarantineRequest(FolderArtQuarantinePreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


class FolderArtRestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")


class PlexFolderArtRepairPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folders: list[Path] = Field(min_length=1)


class PlexFolderArtRepairRequest(PlexFolderArtRepairPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


class PlexAlbumDuplicateAuditRequest(BaseModel):
    """One page of duplicate-album groups, or every group streamed to a report."""

    model_config = ConfigDict(extra="forbid")
    artists: list[str] | None = Field(default=None, min_length=1, max_length=100)
    artist_rating_keys: list[str] | None = Field(default=None, min_length=1, max_length=100)
    status: Literal["all", "consolidate", "keep_separate"] = "all"
    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    details: bool = True
    max_tag_reads: int = Field(default=2_000, ge=0, le=100_000)
    refresh: bool = False
    report: bool = False


class PlexAlbumConsolidationPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    group_ids: list[str] = Field(min_length=1)
    # 0.7.97 part B: same_folder merges same-folder parts only.
    scope: Literal["group", "same_folder"] = "group"


class PlexAlbumConsolidationRequest(PlexAlbumConsolidationPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


class PlexAlbumMergeJournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=100, ge=1, le=1_000)
    group_id: str | None = Field(default=None, min_length=3, max_length=1_100)


PlexArtistClass = Literal[
    "ok", "title_differs", "unrelated", "mixed", "duplicate_items", "unknown_tracks", "empty"
]
_PLEX_RATING_KEY = r"^[0-9A-Za-z_-]{1,128}$"


class PlexArtistAuditRequest(BaseModel):
    """One page of classified Plex artist items, or every one streamed to a report."""

    model_config = ConfigDict(extra="forbid")
    classes: list[PlexArtistClass] | None = Field(default=None, min_length=1, max_length=7)
    query: str | None = Field(default=None, min_length=1, max_length=200)
    rating_keys: list[Annotated[str, Field(pattern=_PLEX_RATING_KEY)]] | None = Field(
        default=None, min_length=1, max_length=1_000
    )
    repairable_only: bool = False
    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    report: bool = False
    refresh: bool = False


class PlexArtistRepairPreviewRequest(BaseModel):
    """1-256 Plex artist items a repair previews or executes."""

    model_config = ConfigDict(extra="forbid")
    rating_keys: list[Annotated[str, Field(pattern=_PLEX_RATING_KEY)]] = Field(
        min_length=1, max_length=256
    )


class PlexArtistRepairRequest(PlexArtistRepairPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


class PlexArtistRepairUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


class PlexArtistMergePreviewRequest(BaseModel):
    """1-256 Plex artist items whose artists' duplicate items a merge previews or executes."""

    model_config = ConfigDict(extra="forbid")
    rating_keys: list[Annotated[str, Field(pattern=_PLEX_RATING_KEY)]] = Field(
        min_length=1, max_length=256
    )


class PlexArtistMergeRequest(PlexArtistMergePreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


class PlexVariousArtistsPreviewRequest(BaseModel):
    """The Various Artists consolidation reads the whole library; no arguments."""

    model_config = ConfigDict(extra="forbid")


class PlexVariousArtistsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str | None = Field(default=None, max_length=128)


class PlexAgentMismatchAuditRequest(BaseModel):
    """``plex.artists.agent_mismatch.audit``."""

    model_config = ConfigDict(extra="forbid")
    rating_keys: list[str] | None = Field(default=None, min_length=1, max_length=256)
    names: list[str] | None = Field(default=None, min_length=1, max_length=256)
    verdicts: list[str] | None = Field(default=None, min_length=1, max_length=8)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=500)
    tag_reads: int = Field(default=8, ge=1, le=50)


class PlexAgentMismatchPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating_keys: list[str] = Field(min_length=1, max_length=256)
    guids: dict[str, str] | None = None


class PlexAgentMismatchExecuteRequest(PlexAgentMismatchPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class PlexAgentMismatchUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fix_ids: list[str] | None = Field(default=None, min_length=1, max_length=1_000)
    run_id: str | None = Field(default=None, min_length=32, max_length=32)


class PlexAgentMismatchJournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    limit: int = Field(default=200, ge=1, le=5_000)


class PlexAgentFileIdsPreviewRequest(BaseModel):
    """``plex.artists.agent_mismatch.file_ids.preview``."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=256)
    from_musicbrainz_ids: list[str] = Field(min_length=1, max_length=16)
    to_musicbrainz_id: str = Field(min_length=36, max_length=64)
    # 0.7.99: files the same-name check keeps apart that a reviewer includes.
    include_paths: list[str] | None = Field(default=None, max_length=256)
    # 0.8.0: the same-name split (file_ids.split_offer): fill empty id fields.
    fill_missing_ids: bool = False


class PlexAgentFileIdsExecuteRequest(PlexAgentFileIdsPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class PlexAgentFileIdsUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


class JointCreditIdsAuditRequest(BaseModel):
    """``library.joint_credit_ids.audit``."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1, max_length=2_000)
    statuses: (
        list[
            Literal[
                "id_names_one_member",
                "unverified",
                "single_act",
                "other_act",
                "ids_cover_credit",
                "no_ids",
                "unreadable",
            ]
        ]
        | None
    ) = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=200, ge=1, le=2_000)


class JointCreditIdsPreviewRequest(BaseModel):
    """``library.joint_credit_ids.preview``."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=256)
    # A reviewer's act name -> MusicBrainz artist id for members no cached credit names.
    member_ids: dict[str, str] | None = Field(default=None, max_length=32)


class JointCreditIdsExecuteRequest(JointCreditIdsPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class JointCreditIdsUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


class LibraryManifestExportRequest(BaseModel):
    """``library.manifest.export``."""

    model_config = ConfigDict(extra="forbid")
    roots: list[str] | None = Field(default=None, min_length=1, max_length=64)
    output_path: str | None = Field(default=None, min_length=1, max_length=4096)
    reuse_from: str | None = Field(default=None, min_length=1, max_length=4096)
    scope: Literal["all_files", "audio_only"] | None = None
    decoded_md5: Literal["lossless", "off"] | None = None


class LibraryManifestVerifyRequest(BaseModel):
    """``library.manifest.verify``."""

    model_config = ConfigDict(extra="forbid")
    manifest_path: str = Field(min_length=1, max_length=4096)
    against_root: str | None = Field(default=None, min_length=1, max_length=4096)
    depth: Literal["full", "sizes"] = "full"


class LibraryManifestCheckRequest(BaseModel):
    """``library.manifest.check`` (0.8.37 part QX)."""

    model_config = ConfigDict(extra="forbid")
    trigger: Literal["manual", "scheduled", "comparison"] = "manual"
    scheduled_for: str | None = Field(default=None, min_length=1, max_length=64)
    status_only: bool = False


_BackupCompareClass = Literal[
    "unexpected", "not_compared", "removed_by_app", "poorer_duplicate", "before_first_scan"
]


class BackupCompareAuditRequest(BaseModel):
    """``library.backup_compare.audit`` (0.8.37 part QX)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    mirror_roots: list[str] | None = Field(default=None, min_length=1, max_length=8)
    report_id: str | None = Field(default=None, min_length=32, max_length=64)
    classes: list[_BackupCompareClass] | None = Field(default=None, min_length=1, max_length=5)
    kinds: list[Literal["missing", "changed", "zero_length", "unreadable"]] | None = Field(
        default=None, min_length=1, max_length=4
    )
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0, le=10_000_000)
    fresh: bool = False
    manifest_check: bool = False


class GenreLossAuditRequest(BaseModel):
    """``library.genres.loss_audit`` (0.8.37 part QX)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    kinds: list[Literal["collapsed", "replaced"]] | None = Field(
        default=None, min_length=1, max_length=2
    )
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0, le=10_000_000)
    read_backups: bool = True


class UnsupportedAudioListRequest(BaseModel):
    """``library.unsupported_audio.list``."""

    model_config = ConfigDict(extra="forbid")
    statuses: list[str] | None = Field(default=None, min_length=1, max_length=2)
    suffixes: list[str] | None = Field(default=None, min_length=1, max_length=64)
    zero_length_only: bool = False
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)


class ActivityRequest(BaseModel):
    """``history.activity`` (0.8.9): the rows the desktop's Activity shows."""

    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=200, ge=1, le=1_000)
    filter: Literal[
        "everything", "file_changes", "decisions", "duplicates", "plex", "tools", "scans"
    ] = "everything"
    query: str | None = Field(default=None, max_length=200)


class ActivityDetailRequest(BaseModel):
    """``history.activity.detail`` (0.8.9): one Activity row's tracks and journal steps."""

    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=3, max_length=200)


class RecentChangesRequest(BaseModel):
    """``history.recent_changes`` (0.8.4): the rows the desktop's Home shows."""

    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=6, ge=1, le=50)


class AlbumCompletenessAuditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["incomplete", "complete", "unknown", "all"] = "incomplete"
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0, le=10_000_000)
    csv_output: bool = False


class AlbumAddToMusicBrainzRequest(BaseModel):
    """``library.albums.add_to_musicbrainz.prepare``: seed MusicBrainz's Add Release form."""

    model_config = ConfigDict(extra="forbid")
    album_key: str = Field(min_length=1, max_length=4096)


class MissingAlbumsReportRequest(BaseModel):
    """``library.missing_albums.report`` (0.8.61): an artist's release groups the Library lacks."""

    model_config = ConfigDict(extra="forbid")
    artist: str = Field(min_length=1, max_length=500)
    artist_id: str | None = Field(default=None, min_length=1, max_length=64)
    types: list[Literal["album", "ep", "single", "live", "compilation", "other"]] | None = Field(
        default=None, min_length=1, max_length=6
    )
    year_from: int | None = Field(default=None, ge=1000, le=2999)
    year_to: int | None = Field(default=None, ge=1000, le=2999)
    official_only: bool | None = None
    title_match: bool | None = None
    include_owned: bool = False
    offset: int = Field(default=0, ge=0, le=4_900, multiple_of=100)
    csv_output: bool = False


class AlbumSplitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(strict=True, min_length=1, max_length=512)


class LibraryAlbumsListRequest(BaseModel):
    """``library.albums.list``: the Library's albums grouped from its tracks."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(default="", max_length=200)
    covers: Literal["any", "missing", "partial"] = "any"
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0, le=10_000_000)
    include_paths: bool = False
    # The Albums view's filters, sorts and one-track choice (application/album_index).
    filter: Literal[
        "needs_attention",
        "no_cover",
        "some_missing",
        "check_cover",
        "small_cover",
        "mixed_covers",
        "not_identified",
        "all",
    ] = "all"
    sort: Literal[
        "album_artist",
        "album",
        "year",
        "tracks",
        "genre",
        "cover_state",
        "missing_covers",
        "recently_added",
        "in_review",
    ] = "album_artist"
    descending: bool = False
    one_track: Literal["show", "hide", "singles"] = "show"


# 0.8.21, rulings (dm)-(dr): the genre rules and the genre repair.
_GenreReason = Literal[
    "junk", "missing", "spelling", "merge", "list", "descriptor", "holiday", "lost", "hierarchy"
]
_GenreSource = Literal[
    "musicbrainz",
    "backups",
    "mirrors",
    "spelling",
    "merge",
    "value",
    "junk_removed",
    "none",
    "musicbrainz_hierarchy",
]


class LibraryPathsCheckRequest(BaseModel):
    """``library.paths.check``: the reasons to list (all when absent) and the page."""

    model_config = ConfigDict(extra="forbid")
    reasons: list[str] | None = Field(default=None, min_length=1, max_length=16)
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0, le=10_000_000)


class GenresClassifyRequest(BaseModel):
    """``library.genres.classify``: the values to classify, or every current genre value."""

    model_config = ConfigDict(extra="forbid")
    values: list[str] | None = Field(default=None, min_length=1, max_length=1_000)
    limit: int = Field(default=500, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0, le=10_000_000)


class GenreRepairPlanRequest(BaseModel):
    """``library.genres.repair.plan``: a new plan (``paths``, ``compare_sources``) or a kept one
    (``plan_id``), and the page of rows to return."""

    model_config = ConfigDict(extra="forbid")
    plan_id: str | None = Field(default=None, min_length=32, max_length=64)
    paths: list[str] | None = Field(default=None, min_length=1)
    reasons: list[_GenreReason] | None = Field(default=None, min_length=1, max_length=9)
    sources: list[_GenreSource] | None = Field(default=None, min_length=1, max_length=9)
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0, le=10_000_000)
    compare_sources: bool = False
    compare_hierarchy: bool = False


class DiscogsStyleReviewRequest(BaseModel):
    """Look up linked Discogs style evidence for one selected track."""

    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=32_767)


class LastFmGenreReviewRequest(BaseModel):
    """Look up attributed Last.fm genre evidence for one selected track."""

    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=32_767)
    scope: Literal["album", "artist"] = "album"


class GenreRepairPreviewRequest(BaseModel):
    """``library.genres.repair.preview``: the rows of a plan to bind."""

    model_config = ConfigDict(extra="forbid")
    plan_id: str | None = Field(default=None, min_length=32, max_length=64)
    paths: list[str] | None = Field(default=None, min_length=1)
    reasons: list[_GenreReason] | None = Field(default=None, min_length=1, max_length=8)
    sources: list[_GenreSource] | None = Field(default=None, min_length=1, max_length=8)
    limit: int | None = Field(default=None, ge=1, le=1_000_000)
    # 0.8.36 part LM: the pre-review's picks (record id -> the genres to write).
    genre_choices: dict[str, list[str]] | None = Field(default=None)
    discogs_style: str | None = Field(default=None, min_length=1, max_length=1024)


class EvidenceConfidenceRefreshRequest(BaseModel):
    """``library.evidence_confidence.refresh`` (0.8.37 part AC2)."""

    model_config = ConfigDict(extra="forbid")
    all_current: bool = False
    limit: int | None = Field(default=None, ge=1, le=10_000_000)
    count_only: bool = False


class EvidenceRefitExecuteRequest(BaseModel):
    """``library.evidence_confidence.refit.execute``: the preview's confirmation id."""

    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(min_length=32, max_length=32, pattern="^[0-9a-f]{32}$")


class EvidenceRefitUndoRequest(BaseModel):
    """``library.evidence_confidence.refit.undo``: the apply's operation id."""

    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32, pattern="^[0-9a-f]{32}$")


class GenresReadRequest(BaseModel):
    """``library.genres.read`` (0.8.36 part LM): every genre of the files read before it."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    limit: int | None = Field(default=None, ge=1, le=10_000_000)
    workers: int | None = Field(default=None, ge=1, le=16)
    count_only: bool = False


class GenreRepairExecuteRequest(BaseModel):
    """``library.genres.repair.execute``: the preview's confirmation and the batch size."""

    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(min_length=64, max_length=64)
    batch_size: int = Field(default=128, ge=1, le=256)
    synchronize_plex: bool = True


class GenreRepairUndoRequest(BaseModel):
    """``library.genres.repair.undo``: one batch's undo operation id."""

    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


# 0.8.17: Use the album's main cover (library.albums.mixed_covers.*).
class MixedCoversPlanRequest(BaseModel):
    """``library.albums.mixed_covers.plan``: the named albums, or every Mixed covers album."""

    model_config = ConfigDict(extra="forbid")
    keys: list[str] | None = Field(default=None, min_length=1)
    status: Literal["all", "offered", "needs_choice", "skipped"] = "all"
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0, le=10_000_000)


class MixedCoversPreviewRequest(BaseModel):
    """``library.albums.mixed_covers.preview``: the albums to check and bind, and the picture
    picked for each tied album (``choices``: album key -> the candidate's SHA-256)."""

    model_config = ConfigDict(extra="forbid")
    keys: list[str] = Field(min_length=1)
    choices: dict[str, str] | None = Field(default=None)


class MixedCoversExecuteRequest(BaseModel):
    """``library.albums.mixed_covers.execute``: the preview's confirmation and the chosen
    odd tracks (default: the ones offered checked)."""

    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(min_length=1, max_length=128)
    record_ids: list[int] | None = Field(default=None)
    synchronize_plex: bool = True
    keys: list[str] | None = Field(default=None, min_length=1)
    choices: dict[str, str] | None = Field(default=None)


# 0.8.4 part C: library statistics snapshots (library.statistics.*).
_SNAPSHOT_TRIGGER = Literal["daily", "after_scan", "after_apply", "manual"]


class LibraryStatisticsListRequest(BaseModel):
    """``library.statistics.snapshots.list``."""

    model_config = ConfigDict(extra="forbid")
    since: str | None = Field(default=None, min_length=1, max_length=64)
    until: str | None = Field(default=None, min_length=1, max_length=64)
    metrics: list[str] | None = Field(default=None, min_length=1, max_length=64)
    triggers: list[_SNAPSHOT_TRIGGER] | None = Field(default=None, min_length=1, max_length=4)
    limit: int = Field(default=500, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0, le=10_000_000)
    newest_first: bool = False


class LibraryStatisticsGetRequest(BaseModel):
    """``library.statistics.snapshots.get``."""

    model_config = ConfigDict(extra="forbid")
    snapshot_id: int | None = Field(default=None, ge=1)
    latest: bool | None = None
    metrics: list[str] | None = Field(default=None, min_length=1, max_length=64)


class LibraryStatisticsTakeRequest(BaseModel):
    """``library.statistics.snapshots.take``."""

    model_config = ConfigDict(extra="forbid")
    metrics: list[str] | None = Field(default=None, min_length=1, max_length=64)


class LibraryStatisticsTrendRequest(BaseModel):
    """``library.statistics.trend``."""

    model_config = ConfigDict(extra="forbid")
    days: int = Field(default=7, ge=1, le=3_650)
    metrics: list[str] | None = Field(default=None, min_length=1, max_length=64)


# 0.8.6: the Analytics figures (analytics.*).
_ANALYTICS_TAB = Literal[
    "overview",
    "collection",
    "formats",
    "lengths",
    "time",
    "genres",
    "artists",
    "health",
    "changes",
    "plex",
    "providers",
]


class AnalyticsFiltersBody(BaseModel):
    """The Analytics filter row: folders, genres (``""`` for none) and a range of years."""

    model_config = ConfigDict(extra="forbid")
    folders: list[Annotated[str, Field(min_length=1, max_length=1_024)]] | None = Field(
        default=None, max_length=64
    )
    genres: list[Annotated[str, Field(max_length=1_024)]] | None = Field(
        default=None, max_length=64
    )
    year_from: int | None = Field(default=None, ge=1_800, le=2_100)
    year_to: int | None = Field(default=None, ge=1_800, le=2_100)
    year_by: str = Field(
        default="release", max_length=8, description="Use release, original or added year."
    )


class AnalyticsFacetBody(BaseModel):
    """One Analytics bar: a dimension and one of its values (a row's ``drill.facet``)."""

    model_config = ConfigDict(extra="forbid")
    dimension: str = Field(min_length=1, max_length=64)
    value: str = Field(max_length=1_024)


class AnalyticsMetricsRequest(BaseModel):
    """``analytics.metrics``."""

    model_config = ConfigDict(extra="forbid")
    tab: _ANALYTICS_TAB | None = None
    metrics: list[str] | None = Field(default=None, min_length=1, max_length=64)
    filters: AnalyticsFiltersBody | None = None


class AnalyticsCatalogRequest(BaseModel):
    """``analytics.catalog``."""

    model_config = ConfigDict(extra="forbid")
    filter_options: bool = False


class AnalyticsTracksRequest(BaseModel):
    """``analytics.tracks``."""

    model_config = ConfigDict(extra="forbid")
    facet: AnalyticsFacetBody | None = None
    # 0.8.61: several bars of one chart (the desktop's multi-selection): the tracks of any of
    # them (OR within a dimension, AND across dimensions), with ``facet`` if given.
    facets: list[AnalyticsFacetBody] | None = Field(default=None, max_length=256)
    # 0.8.61: what the figure counted (a row's ``drill.level``): albums or artists add their
    # count among the listed tracks.
    level: Literal["tracks", "albums", "artists"] | None = None
    filters: AnalyticsFiltersBody | None = None
    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0, le=10_000_000)


class PlexArtistJournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=100, ge=1, le=1_000)
    rating_key: str | None = Field(default=None, pattern=_PLEX_RATING_KEY)
    batch_id: str | None = Field(default=None, min_length=32, max_length=32)


ArtistNameClass = Literal["auto", "featured", "review", "needs_decision", "keep_separate"]
UnifyClass = Literal["auto", "featured", "review"]


class ArtistNameAuditRequest(BaseModel):
    """One page of artist identities, or every identity streamed to a report."""

    model_config = ConfigDict(extra="forbid")
    classes: list[ArtistNameClass] | None = Field(default=None, min_length=1, max_length=5)
    query: str | None = Field(default=None, min_length=1, max_length=200)
    identity_ids: list[str] | None = Field(default=None, min_length=1, max_length=100)
    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    report: bool = False
    refresh: bool = False


class ArtistNameOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canonical: str = Field(min_length=1, max_length=500)
    identity_id: str | None = Field(default=None, min_length=3, max_length=502)
    note: str | None = Field(default=None, min_length=1, max_length=1_000)


class ArtistNameOverrideRemoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identity_id: str = Field(min_length=3, max_length=502)


class ArtistNameAuthorityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=1_000, ge=1, le=10_000)
    offset: int = Field(default=0, ge=0)


class ArtistNameUnifyPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1, max_length=256)
    identity_ids: list[str] | None = Field(default=None, min_length=1, max_length=100)
    classes: list[UnifyClass] | None = Field(default=None, min_length=1, max_length=3)
    synchronize_plex: bool = True
    merge_plex_artists: bool = True
    # 0.7.49: merge the album containers the unification provably split (journaled).
    merge_album_splits: bool = True


class ArtistNameUnifyRequest(ArtistNameUnifyPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


class ArtistNameUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)
    synchronize_plex: bool = True


ReleaseIdStatus = Literal[
    "ok",
    "set_release",
    "remove_stale",
    "unverified",
    "changed_since_scan",
    "changed_since_write",
    "unreadable",
    "not_album_write",
]


class ReleaseIdAuditRequest(BaseModel):
    """One page of written files (or every one streamed to a report)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    folder: str | None = Field(default=None, min_length=1, max_length=32_767)
    statuses: list[ReleaseIdStatus] | None = Field(default=None, min_length=1, max_length=8)
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)
    report: bool = False


class ReleaseIdRepairPreviewRequest(BaseModel):
    """1-256 written files whose MusicBrainz identifiers a repair writes."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=256)
    include_unverified: bool = False
    check_plex_albums: bool = True


class ReleaseIdRepairRequest(ReleaseIdRepairPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


class ReleaseIdUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


IdentificationRepairReason = Literal[
    "approved_manual",
    "approved_full_auto",
    "reviewer_values",
    "research_one_candidate",
    "research_matched_tags",
    "research_reviewer_values",
    "reviewer_decision_written",
    "research_several_candidates",
    "kept_unresolved",
    "research_no_candidate",
    "reviewer_decision_kept",
]


class IdentificationRepairPreviewRequest(BaseModel):
    """0.8.13 (part X): the rows whose reset identification state a repair derives."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    reasons: list[IdentificationRepairReason] | None = Field(
        default=None, min_length=1, max_length=11
    )
    item_limit: int = Field(default=50, ge=0, le=500)


class IdentificationRepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(min_length=64, max_length=64)
    paths: list[str] | None = Field(default=None, min_length=1)
    reasons: list[IdentificationRepairReason] | None = Field(
        default=None, min_length=1, max_length=11
    )


CreditStatus = Literal[
    "lost", "ok", "unverifiable", "changed_since_scan", "changed_since_write", "unreadable"
]


class CreditsAuditRequest(BaseModel):
    """One page of written files (or every one streamed to a report)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    statuses: list[CreditStatus] | None = Field(default=None, min_length=1, max_length=6)
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)
    report: bool = False


class CreditsRepairPreviewRequest(BaseModel):
    """1-256 audited files whose credits a repair writes back."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=256)


class CreditsRepairRequest(CreditsRepairPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


class CreditsUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


CommentFrameStatus = Literal[
    "copied",
    "already_present",
    "unproven",
    "changed_since_scan",
    "changed_since_write",
    "unreadable",
]


class StaleFramesAuditRequest(BaseModel):
    """Written albums' stale compilation frames."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    statuses: (
        list[
            Literal["stale", "aligned", "various_artists_album", "unreadable", "unsupported_format"]
        ]
        | None
    ) = Field(default=None, min_length=1, max_length=5)
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)


class TrackTotalsAuditRequest(BaseModel):
    """Track numbers and totals larger than the album's track count."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)


class TitleRepeatsAuditRequest(BaseModel):
    """Repeated titles inside one album or show (the repeated-title rule)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)


class StaleFramesRewritePreviewRequest(BaseModel):
    """The batch rewrite of written albums' stale album frames."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1, max_length=1_000)
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)


class StaleFramesRewriteExecuteRequest(StaleFramesRewritePreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=64)
    synchronize_plex: bool = True


class StaleFramesRewriteUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_ids: list[str] = Field(min_length=1)


class ContentClassesAuditRequest(BaseModel):
    """Non-music content's classes (read-only)."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    folders: list[str] | None = Field(default=None, min_length=1, max_length=64)
    classes: list[str] | None = Field(default=None, min_length=1, max_length=11)
    include_music: bool = False
    limit: int = Field(default=200, ge=1, le=2_000)
    offset: int = Field(default=0, ge=0)
    signal_limit: int = Field(default=50, ge=0, le=2_000)
    transcribe: bool = False


class ContentClassesGroupingsRequest(BaseModel):
    """The values rows of non-music content."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    rows: list[dict[str, Any]] | None = Field(default=None, min_length=1)
    source_years: dict[str, int] | None = None
    lookup_source_years: bool = False
    signal_limit: int = Field(default=50, ge=0, le=2_000)


class CommentFramesAuditRequest(BaseModel):
    """Written files that hold a frame copied from the ID3v1 comment."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    statuses: list[CommentFrameStatus] | None = Field(default=None, min_length=1, max_length=6)
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)
    report: bool = False


class CommentFramesRepairPreviewRequest(BaseModel):
    """1-256 audited files whose copied comment frame a repair removes."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=256)


class CommentFramesRepairRequest(CommentFramesRepairPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


class CommentFramesUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


DuplicateCopiesStatus = Literal["copies", "kept_by_album_scope", "keep_separate", "unproven"]


class DuplicateCopiesAuditRequest(BaseModel):
    """Groups of files that are copies of one recording."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=1)
    statuses: list[DuplicateCopiesStatus] | None = Field(default=None, min_length=1, max_length=3)
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)
    report: bool = False
    patterns: Literal["compare", "saved", "checkpoint"] | None = None
    pattern: str | None = None
    search: str = Field(default="", max_length=160)
    subsets: list[Literal["lossless", "many_copies", "skipped", "plex", "removable", "kept"]] = (
        Field(default_factory=list, max_length=6)
    )
    skipped_groups: list[str] = Field(default_factory=list)
    # 0.8.61: a paused comparison continues; ``stop`` is a deprecated alias of ``pause``.
    from_checkpoint: Literal["auto", "continue", "start_over"] = "auto"
    max_groups: int | None = Field(default=None, ge=1)
    control: Literal["pause", "stop", "cancel"] | None = None


class DuplicatePlexFactsRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comparison_id: str = Field(pattern="^[0-9a-f]{32}$")


class DuplicateExclusionsRememberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=2, max_length=30)
    kept_paths: list[str] | None = Field(default=None, min_length=1, max_length=30)


class DuplicateWaveformsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=9)


class DuplicateExclusionsForgetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    exclusion_id: str = Field(min_length=64, max_length=64)


class DuplicateCopiesRemovePreviewRequest(BaseModel):
    """The files of 1-256 duplicate groups whose other copies a removal removes."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=2, max_length=1_024)
    group_ids: list[str] | None = Field(default=None, min_length=1, max_length=256)
    synchronize_plex: bool = True
    kept_paths: list[str] | None = None
    # 0.8.10: group id -> the path of the copy kept instead of the ranked copy
    # of its own format class (the other class's kept copy stays kept).
    keep: dict[str, str] | None = Field(default=None, max_length=256)
    allow_other_albums: bool = False
    # 0.9.11: the copies made in the Sound workshop to remove too; the others are left alone.
    remove_own_copies: list[str] = Field(default_factory=list, max_length=1_024)
    playlist_removal_choice: PlaylistRemovalChoice | None = None


class DuplicateCopiesRemoveRequest(DuplicateCopiesRemovePreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)
    playlist_exception_confirmation_id: str | None = Field(default=None, max_length=128)


def _keep_paths(keep: dict[str, str] | None) -> dict[str, Path] | None:
    """0.8.10: a removal's chosen kept copies as paths."""

    return None if not keep else {group_id: Path(path) for group_id, path in keep.items()}


class DuplicateVerifyPathsRequest(BaseModel):
    """0.8.10: the files ``duplicates.verify`` hashes."""

    model_config = ConfigDict(extra="forbid")
    fingerprint_digest: str | None = Field(default=None, max_length=64)
    paths: list[str] | None = Field(default=None, min_length=2)


class DuplicateCopiesRestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(min_length=32, max_length=32)
    undo_metadata_carry: bool = True


# 0.7.98 part A: removed copies' user data restored from a Plex database backup.
DuplicateUserDataStatus = Literal[
    "restorable",
    "nothing_lost",
    "shared_identity",
    "already_restored",
    "not_in_backup",
    "no_retained_copy",
    "target_not_in_plex",
]
DuplicateUserDataCarryState = Literal[
    "STARTED", "CARRIED", "PARTIAL", "FAILED", "UNDONE", "UNDO_FAILED"
]


class DuplicateUserDataAuditRequest(BaseModel):
    """``library.duplicates.user_data.audit``: a Plex database backup (a copy of
    com.plexapp.plugins.library.db-YYYY-MM-DD) and the removals to compare with it."""

    model_config = ConfigDict(extra="forbid")
    backup_path: str = Field(min_length=1, max_length=4_096)
    # Older backups that fill the gaps, newest first (a copy the first backup lacks).
    fallback_backup_paths: list[str] | None = Field(default=None, min_length=1, max_length=16)
    account_id: int = Field(default=1, ge=0, le=1_000_000)
    run_ids: list[str] | None = Field(default=None, min_length=1, max_length=256)
    statuses: list[DuplicateUserDataStatus] | None = Field(default=None, min_length=1, max_length=7)
    limit: int = Field(default=500, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0)


class DuplicateUserDataRestorePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    backup_path: str = Field(min_length=1, max_length=4_096)
    # Older backups that fill the gaps, newest first (a copy the first backup lacks).
    fallback_backup_paths: list[str] | None = Field(default=None, min_length=1, max_length=16)
    account_id: int = Field(default=1, ge=0, le=1_000_000)
    run_ids: list[str] | None = Field(default=None, min_length=1, max_length=256)


class DuplicateUserDataRestoreRequest(DuplicateUserDataRestorePreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class DuplicateUserDataUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


class DuplicateUserDataJournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    # 0.8.0: a removal's run id or a planned run's batch_run_id.
    duplicates_run_id: str | None = Field(default=None, min_length=32, max_length=32)
    states: list[DuplicateUserDataCarryState] | None = Field(
        default=None, min_length=1, max_length=6
    )
    limit: int = Field(default=200, ge=1, le=5_000)


# 0.7.88 part B: audio-quality profiles and the re-audit of past removals.
AudioQualityScope = Literal["duplicate_candidates", "library", "past_removals"]


class AudioQualityAnalyzeRequest(BaseModel):
    """``library.audio_quality.analyze``: Selected audio files analysed now."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1)
    reanalyze: bool = False
    decode: bool | None = None


class AudioQualityMissingRequest(BaseModel):
    """``library.audio_quality.missing``: the files of a scope without a current profile."""

    model_config = ConfigDict(extra="forbid")
    scope: AudioQualityScope = "duplicate_candidates"
    paths: list[Path] | None = Field(default=None, min_length=1)
    roots: list[Path] | None = Field(default=None, min_length=1, max_length=256)
    skip_folders: list[str] | None = Field(default=None, max_length=64)
    include_failed: bool = False
    reanalyze: bool = False
    limit: int | None = Field(default=None, ge=1)
    count_only: bool = False


# 0.8.37 (part RP): the full-decode verification audit.
DecodeVerifyMode = Literal["missing", "not_verified_since", "all", "stream_only"]
DecodeVerdict = Literal["verified", "attention", "damaged", "undecodable", "decoder_missing"]


class DecodeVerifyCheckRequest(BaseModel):
    """``library.decode_verify.check``: Selected Library files verified now by a full decode."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1)
    reverify: bool = False


class DecodeVerifyAuditRequest(BaseModel):
    """``library.decode_verify.audit``: the Library verified by a full decode, in lane-admitted
    chunks."""

    model_config = ConfigDict(extra="forbid")
    mode: DecodeVerifyMode = "missing"
    since: str | None = Field(default=None, min_length=4, max_length=40)
    paths: list[Path] | None = Field(default=None, min_length=1)
    roots: list[Path] | None = Field(default=None, min_length=1, max_length=256)
    include_failed: bool = False
    limit: int | None = Field(default=None, ge=1)
    count_only: bool = False
    # 0.8.64: files read at once by mode stream_only.
    workers: int | None = Field(default=None, ge=1, le=8)


class LoudnessAuditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1, max_length=256)
    limit: int = Field(default=100, ge=1, le=256)
    offset: int = Field(default=0, ge=0)


class LoudnessPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[Path] = Field(min_length=1, max_length=256)


class LoudnessExecuteRequest(LoudnessPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class LossyOriginAuditRequest(BaseModel):
    paths: list[str] | None = None


class AudioTrimFindRequest(BaseModel):
    """``audio.trim.find``."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    again: bool = False
    only_unreadable: bool = False


class AudioTrimFindingsRequest(BaseModel):
    """``audio.trim.findings``: one page of what was found."""

    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    state: Literal["new", "dismissed", "trimmed"] = "new"
    reasons: list[Literal["silence", "previous_song", "next_song", "compare"]] | None = None
    confidences: list[Literal["sure", "likely", "check"]] | None = None
    ids: list[int] | None = Field(default=None, min_length=1, max_length=500)


class AudioTrimDismissRequest(BaseModel):
    """``audio.trim.dismiss``."""

    model_config = ConfigDict(extra="forbid")
    ids: list[int] = Field(min_length=1, max_length=1_000)
    restore: bool = False


class DecodeVerifyFindingsRequest(BaseModel):
    """``library.decode_verify.findings``: what the full decode found."""

    model_config = ConfigDict(extra="forbid")
    statuses: list[DecodeVerdict] | None = Field(default=None, min_length=1, max_length=5)
    paths: list[Path] | None = Field(default=None, min_length=1)
    include_summary: bool = True
    limit: int = Field(default=100, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)


# 0.8.14: the cover facts.
CoverFactsSummaryFilter = Literal["all", "attention", "mixed", "small"]


class ChangedFilesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    paths: list[str] | None = Field(default=None, min_length=1)
    folder: str | None = None
    speed: Literal["gentle", "normal", "fast"] = "gentle"
    hours: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class ChangedFilesPreviewRequest(ChangedFilesRequest):
    use_filter: Literal["everything", "saved_since", "saved", "tags"] | None = None


class ChangedFilesRunRequest(ChangedFilesRequest):
    remember: bool = False
    accept: str | None = None
    selected: list[str] | None = Field(default=None, min_length=1, max_length=500)
    give_up: bool = False


class ChangedFilesResultsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    paths: list[str] | None = Field(default=None, min_length=1)
    folder: str | None = None
    limit: int = Field(default=100, ge=1, le=500)
    after: str | None = None
    outcome: str | None = None


class ChangedFilesUndoPreviewRequest(BaseModel):
    """``library.changed_files.undo.preview`` (0.9.10): one decision's run, or its numbers."""

    model_config = ConfigDict(extra="forbid", strict=True)
    run_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    decisions: list[int] | None = Field(default=None, min_length=1, max_length=500)


class ChangedFilesUndoExecuteRequest(ChangedFilesUndoPreviewRequest):
    """``library.changed_files.undo.execute``: the same choice with its confirmation."""

    confirmation_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class IntegrityRecheckRequest(BaseModel):
    """``library.integrity_recheck.run`` (0.8.63): the files an older version of the integrity
    audit checked, audited again. 0.9.10: also those never checked, or all of them."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    limit: int | None = Field(default=None, ge=1)
    count_only: bool = False
    which: Literal["outdated", "never_checked", "all"] = "outdated"
    folder: Path | None = None
    checked_before: AwareDatetime | None = None


class CoverFactsReadRequest(BaseModel):
    """``library.cover_facts.read``: the Library files without current cover facts."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    reread: bool = False
    include_unreadable: bool = False
    limit: int | None = Field(default=None, ge=1)
    workers: int | None = Field(default=None, ge=1, le=4)
    count_only: bool = False


class CoverFactsStartRequest(BaseModel):
    """``library.cover_facts.start``: the read as an operation run."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(default=None, min_length=1)
    reread: bool = False
    include_unreadable: bool = False
    limit: int | None = Field(default=None, ge=1)
    workers: int | None = Field(default=None, ge=1, le=4)


class CoverFactsSummaryRequest(BaseModel):
    """``library.cover_facts.summary``: each album's pictures compared."""

    model_config = ConfigDict(extra="forbid")
    filter: CoverFactsSummaryFilter = "attention"
    min_pixels: int | None = Field(default=None, ge=1, le=100_000)
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)


class DuplicatesReauditPreviewRequest(BaseModel):
    """``library.duplicates.reaudit.preview``: past removal groups ranked again."""

    model_config = ConfigDict(extra="forbid")
    run_ids: list[str] | None = Field(default=None, min_length=1, max_length=256)
    group_keys: list[str] | None = Field(default=None, min_length=1, max_length=2_000)
    limit: int = Field(default=200, ge=1, le=2_000)
    offset: int = Field(default=0, ge=0)
    require_analysis: bool = True
    # 0.8.36 part DQ: the approved swap proposals as the group keys.
    approved: bool = False
    playlist_removal_choice: PlaylistRemovalChoice | None = None


class DuplicatesReauditRequest(DuplicatesReauditPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)
    playlist_exception_confirmation_id: str | None = Field(default=None, max_length=128)
    synchronize_plex: bool = True
    confirm_review: bool = False


# 0.8.36 part DQ: the reviewed list of the re-audit's swap proposals.
DuplicateSwapState = Literal["proposed", "approved", "rejected", "applied", "failed", "stale"]
DuplicateSwapVerdict = Literal["swap", "restore_keep_both", "album_swap", "different_recording"]


class DuplicatesReauditProposeRequest(BaseModel):
    """``library.duplicates.reaudit.propose``: record the actionable swaps for review."""

    model_config = ConfigDict(extra="forbid")
    run_ids: list[str] | None = Field(default=None, min_length=1, max_length=256)
    require_analysis: bool = True
    measure_prints: bool = True


class DuplicatesReauditProposalsRequest(BaseModel):
    """``library.duplicates.reaudit.proposals``: the reviewed list."""

    model_config = ConfigDict(extra="forbid")
    states: list[DuplicateSwapState] | None = Field(default=None, min_length=1, max_length=6)
    verdicts: list[DuplicateSwapVerdict] | None = Field(default=None, min_length=1, max_length=4)
    pattern: str | None = None
    limit: int = Field(default=200, ge=1, le=2_000)
    offset: int = Field(default=0, ge=0)


class DuplicatesReauditDecideRequest(BaseModel):
    """``library.duplicates.reaudit.decide``: approve, reject or reopen proposals."""

    model_config = ConfigDict(extra="forbid")
    keys: list[str] = Field(min_length=1, max_length=2_000)
    decision: Literal["approve", "reject", "reopen"]
    note: str | None = Field(default=None, max_length=2_000)


# 0.7.82 part B: the built-in Plex check.
PlexCheckStatus = Literal["different", "misfiled", "va_split", "album_split", "not_in_plex"]
PlexSyncFieldName = Literal["title", "artist", "album_artist", "album", "date", "artwork"]


class PlexCheckRequest(BaseModel):
    """``plex.check``: written files (current or former paths), optional earlier rating keys."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=100_000)
    rating_keys: dict[str, str] | None = Field(default=None, max_length=100_000)
    verify_artwork: bool | None = None


class PlexRegroupPreviewRequest(BaseModel):
    """Plex regrouping after tag writes."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=5_000)


class PlexRegroupExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=5_000)
    confirmation_id: str = Field(min_length=1, max_length=64)


class PlexRegroupJournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    limit: int = Field(default=200, ge=1, le=5_000)


class PlexPostScanSweepPreviewRequest(BaseModel):
    """``plex.post_scan_sweep.preview``."""

    model_config = ConfigDict(extra="forbid")
    after_rating_key: str | None = Field(default=None, min_length=1, max_length=20)
    limit: int = Field(default=20_000, ge=1, le=20_000)


class PlexPostScanSweepExecuteRequest(PlexPostScanSweepPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class PlexRegroupUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    regroup_id: str | None = Field(default=None, min_length=32, max_length=32)
    run_id: str | None = Field(default=None, min_length=32, max_length=32)


class PlexCheckResyncPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=100_000)
    statuses: list[PlexCheckStatus] | None = Field(default=None, min_length=1, max_length=5)
    fields: list[PlexSyncFieldName] | None = Field(default=None, min_length=1, max_length=6)
    rating_keys: dict[str, str] | None = Field(default=None, max_length=100_000)


class PlexCheckResyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=100_000)
    confirmation_id: str = Field(min_length=1, max_length=128)
    fields: list[PlexSyncFieldName] | None = Field(default=None, min_length=1, max_length=6)


class PlexCheckFolderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folders: list[str] = Field(min_length=1, max_length=16)


class PlexMisfiledAuditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    artists: list[str] | None = Field(default=None, min_length=1, max_length=256)
    added_since: str | None = Field(default=None, min_length=1, max_length=64)
    limit: int = Field(default=200, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0)
    report: bool = False


# 0.7.89: Various Artists albums Plex split under their track artists.
class PlexVariousArtistsSplitsAuditRequest(BaseModel):
    """``plex.various_artists_splits.audit``: every Plex track once against the tags."""

    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=200, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0)
    album_limit: int = Field(default=200, ge=0, le=5_000)
    folders: list[str] | None = Field(default=None, min_length=1, max_length=10_000)
    refresh: bool = True
    compilation_reads: int = Field(default=5_000, ge=0, le=100_000)
    report: bool = False


class PlexVariousArtistsSplitsRepairPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folders: list[str] | None = Field(default=None, min_length=1)
    limit: int | None = Field(default=None, ge=1)
    refresh: bool = False
    compilation_reads: int = Field(default=5_000, ge=0, le=100_000)


class PlexVariousArtistsSplitsRepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1)
    confirmation_id: str = Field(min_length=1, max_length=128)


PlexVariousArtistsSplitState = Literal["STARTED", "REPAIRED", "UNVERIFIED", "FAILED"]


class PlexVariousArtistsSplitsJournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    states: list[PlexVariousArtistsSplitState] | None = Field(
        default=None, min_length=1, max_length=4
    )
    limit: int = Field(default=200, ge=1, le=5_000)


# 0.7.89: playlist entries that still point to removed duplicate copies.
class DuplicateRemovalPlaylistsAuditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    playlist_keys: list[str] | None = Field(default=None, min_length=1, max_length=1_000)
    limit: int = Field(default=500, ge=1, le=5_000)
    offset: int = Field(default=0, ge=0)


class DuplicateRemovalPlaylistRepairPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    playlist_keys: list[str] | None = Field(default=None, min_length=1, max_length=1_000)


class DuplicateRemovalPlaylistRepairRequest(DuplicateRemovalPlaylistRepairPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class DuplicateRemovalPlaylistRepairUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


PlaylistRepairState = Literal["STARTED", "EDITED", "FAILED", "UNDONE", "UNDO_FAILED"]


class PlexRepeatAuditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    playlist_key: str | None = Field(default=None, pattern=r"^[1-9][0-9]{0,19}$")


class PlexRepeatPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    playlist_key: str = Field(pattern=r"^[1-9][0-9]{0,19}$")


class PlexRepeatPrepareRequest(PlexRepeatPreviewRequest):
    plan_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class PlexRepeatExecuteRequest(PlexRepeatPreviewRequest):
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{32}\.[0-9a-f]{64}$")


class PlexRepeatUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class M3uPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str | None = None
    name: str | None = None
    allow_missing: bool = False
    preview_id: str | None = None
    skipped_only: bool = False
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=100)


class M3uExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str


class PlexRecipeListRequest(BaseModel):
    limit: int = Field(default=100, ge=1, le=500)
    include_targets: bool = False
    recipe_id: str | None = Field(default=None, description="List only this recipe's changes.")


class PlexRecipeSaveRequest(BaseModel):
    recipe: PlaylistRecipeInput = Field(description="Recipe for Plex or a mapped playlist file.")
    recipe_id: str | None = None


class PlexRecipeRequest(BaseModel):
    recipe_id: str


class PlexRecipePreviewRequest(BaseModel):
    """0.9.7: a saved recipe's ``recipe_id``, the unsaved ``recipe`` (nothing is saved), or
    both: unsaved edits of that saved recipe."""

    model_config = ConfigDict(extra="forbid")
    recipe_id: str | None = None
    recipe: PlaylistRecipeInput | None = Field(
        default=None, description="Unsaved rules to preview before Save (never confirmable)."
    )


class PlexRecipeExecuteRequest(PlexRecipeRequest):
    confirmation_id: str


class PlexRecipeUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change_id: str
    mode: Literal["undo", "preview_keep", "keep"] = "undo"
    confirmation_id: str | None = None


class DuplicateRemovalPlaylistJournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    states: list[PlaylistRepairState] | None = Field(default=None, min_length=1, max_length=5)
    limit: int = Field(default=200, ge=1, le=5_000)


# 0.7.82 part B: tool-planned batches.
class PlannedBatch(BaseModel):
    """One batch of a plan as its preview returned it (other preview fields may be echoed)."""

    model_config = ConfigDict(extra="allow")
    paths: list[str] = Field(min_length=1, max_length=1_024)
    confirmation_id: str = Field(min_length=1, max_length=128)


class DuplicateCopiesBatchesPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, min_length=2)
    pattern: str | None = None
    pilot: bool = True
    comparison_id: str | None = None
    synchronize_plex: bool = True
    kept_paths: list[str] | None = None
    retry_refused: bool = False
    # 0.7.87: this plan's duplicates_batch_oversized and duplicates_batch_split_groups.
    oversized_components: Literal["split_by_album", "refuse"] | None = None
    split_groups: Literal["refuse", "plan_parts"] | None = None


class DuplicateCopiesBatchesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batches: list[PlannedBatch] = Field(min_length=1)
    confirmation_id: str = Field(min_length=1, max_length=128)
    synchronize_plex: bool = True
    kept_paths: list[str] | None = None


class FullAutoBatchesPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1)
    naming_template: str | None = Field(default=None, min_length=1, max_length=500)
    path_update_mode: Literal["standardized", "keep_current"] | None = None
    artwork_choices: dict[str, dict[str, Any]] | None = Field(default=None)
    retry_refused: bool = False


class FullAutoBatchesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batches: list[PlannedBatch] = Field(min_length=1)
    confirmation_id: str = Field(min_length=1, max_length=128)
    naming_template: str | None = Field(default=None, min_length=1, max_length=500)
    path_update_mode: Literal["standardized", "keep_current"] | None = None
    artwork_choices: dict[str, dict[str, Any]] | None = Field(default=None)


class RecoveryRestorePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_ids: list[str] | None = Field(default=None, min_length=1)
    operation_ids: list[str] | None = Field(default=None, min_length=1)
    undo_metadata_carry: bool = True
    synchronize_plex: bool | None = None
    retry_refused: bool = False


class RecoveryRestoreRequest(RecoveryRestorePreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class RecoveryRestoreUndoPreviewRequest(BaseModel):
    """The restore to undo; without an id, the newest one that has an Undo."""

    model_config = ConfigDict(extra="forbid")
    restore_run_id: str | None = Field(default=None, min_length=32, max_length=32)
    synchronize_plex: bool | None = None


class RecoveryRestoreUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    restore_run_id: str = Field(min_length=32, max_length=32)
    confirmation_id: str = Field(min_length=1, max_length=128)
    playlist_exception_confirmation_id: str | None = Field(
        default=None, min_length=1, max_length=128
    )
    synchronize_plex: bool | None = None


def _operation_arguments(request: BaseModel) -> dict[str, Any]:
    """A request model's fields as an operation's arguments (absent optional ones left out)."""

    return request.model_dump(mode="json", exclude_none=True)


class DuplicateAlbumsAuditRequest(BaseModel):
    """The whole albums past duplicates removals broke, and those removed whole (status
    removed_whole); each position is judged by its latest removal."""

    model_config = ConfigDict(extra="forbid")
    run_ids: list[str] | None = Field(default=None, min_length=1, max_length=256)
    limit: int = Field(default=200, ge=1, le=1_000)
    offset: int = Field(default=0, ge=0)
    report: bool = False


class ArtistNameJournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=100, ge=1, le=1_000)
    kinds: list[Literal["unify", "unify_undo", "plex_artist_merge", "override"]] | None = Field(
        default=None, min_length=1, max_length=4
    )


class PlexPlaylistCarryListRequest(BaseModel):
    """The playlist carry journal."""

    model_config = ConfigDict(extra="forbid")
    states: list[Literal["CAPTURED", "RETARGETED", "CARRIED", "FAILED", "ABANDONED"]] | None = (
        Field(default=None, min_length=1, max_length=5)
    )
    limit: int = Field(default=200, ge=1, le=5_000)


class PlexPlaylistCarryPreviewRequest(BaseModel):
    """Open carries to run (default all), successors to name, carries to dismiss."""

    model_config = ConfigDict(extra="forbid")
    carry_ids: list[str] | None = Field(default=None, min_length=1)
    successors: dict[str, str] | None = None
    dismiss: list[str] | None = Field(default=None, min_length=1)
    settle: Literal["restore", "leave", "undo"] | None = None


class PlexPlaylistCarryRequest(PlexPlaylistCarryPreviewRequest):
    confirmation_id: str | None = Field(default=None, max_length=128)


# 0.8.x (unreleased): Plex ratings and plays follow renamed files.
RenameUserDataCarryState = Literal[
    "STARTED",
    "MOVED",
    "ABANDONED",
    "CARRIED",
    "PARTIAL",
    "FAILED",
    "NOT_NEEDED",
    "UNDONE",
    "UNDO_FAILED",
]


class PlexRenameUserDataListRequest(BaseModel):
    """The rename user-data journal."""

    model_config = ConfigDict(extra="forbid")
    states: list[RenameUserDataCarryState] | None = Field(default=None, min_length=1, max_length=9)
    run_id: str | None = Field(default=None, min_length=32, max_length=32)
    limit: int = Field(default=200, ge=1, le=5_000)


class PlexRenameUserDataCarryPreviewRequest(BaseModel):
    """Open rename user-data carries to run (default all)."""

    model_config = ConfigDict(extra="forbid")
    carry_ids: list[str] | None = Field(default=None, min_length=1, max_length=1_000)


class PlexRenameUserDataCarryRequest(PlexRenameUserDataCarryPreviewRequest):
    confirmation_id: str = Field(min_length=1, max_length=128)


class PlexRenameUserDataUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=32, max_length=32)


class LibraryPlayRequest(BaseModel):
    """One library file by path, BeatNeat track number or Plex rating key."""

    model_config = ConfigDict(extra="forbid")
    path: str | None = Field(default=None, min_length=1, max_length=32_767)
    rating_key: str | None = Field(default=None, min_length=1, max_length=12)
    start_seconds: float | None = Field(default=None, ge=0, le=86_400)
    preview_seconds: float | None = Field(default=None, ge=1, le=600)
    player: Literal["builtin", "default_app"] | None = None
    track_id: int | None = Field(default=None, strict=True, ge=1, le=2**63 - 1)
    follow_renames: bool = Field(default=False, strict=True)


class PlexTrackLinksRequest(BaseModel):
    """1-500 library paths and/or Plex rating keys to link to Plex."""

    model_config = ConfigDict(extra="forbid")
    paths: list[str] | None = Field(default=None, max_length=500)
    rating_keys: list[str] | None = Field(default=None, max_length=500)


# 0.9.11: the registered operation of the request that is being answered.
_REQUEST_ACTIVITY: ContextVar[tuple[ActivityRegistry, str] | None] = ContextVar(
    "beatneat_request_activity", default=None
)


class _WorkingRoute(APIRoute):
    """0.9.11: a request's operation runs until the thread that does its work has ended. A closing
    server gives writing back only then, also when uvicorn gave the request up meanwhile."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        # First, so that FastAPI has looked at the endpoint and not again at what wraps it.
        handler = super().get_route_handler()
        answer = self.dependant.call
        if answer is not None and not iscoroutinefunction(answer):

            @functools.wraps(answer)
            def on_its_thread(*args: Any, **values: Any) -> Any:
                running = _REQUEST_ACTIVITY.get()
                if running is None:
                    return answer(*args, **values)
                activity, activity_id = running
                with activity.on_this_thread(activity_id):
                    return answer(*args, **values)

            self.dependant.call = on_its_thread
        return handler


def _worker_threads() -> dict[str, int] | None:
    """The server's worker threads in use (call on the event loop), or None when unknown."""

    try:
        limiter = anyio.to_thread.current_default_thread_limiter()
    except Exception:
        return None
    return {"busy": int(limiter.borrowed_tokens), "capacity": int(limiter.total_tokens)}


def _bad_request(exc: ValueError) -> HTTPException:
    if isinstance(exc, ArgumentRefused):
        # The arguments of a run that is submitted or continued.
        return HTTPException(
            status_code=ARGUMENT_STATUS, detail=exc.http_detail(inside=("body", "arguments"))
        )
    # Keep the string detail for existing clients of both drain cancellation routes.
    headers = (
        {"X-BeatNeat-Error": "writer_exiting"} if isinstance(exc, WriterExitingError) else None
    )
    return HTTPException(status_code=400, detail=str(exc), headers=headers)


def _refusals_as_400[T](call: Callable[[], T]) -> T:
    """A refusal (``ValueError``) of a dedicated route is a 400, as on the generic route."""

    try:
        return call()
    except LetterRepairChanged as exc:
        raise HTTPException(status_code=409, detail=exc.document()) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


# Routes a probe answers without registering itself as work (0.7.54). 0.7.78: reading a run
# (a client polls it) is a probe too, so polling never makes the server look busy.
_PROBE_ROUTES = frozenset(
    {
        "/health",
        "/v1/status/busy",
        "/v1/system/activity",
        "/v1/system/status",
        "/v1/operations/runs",
        "/v1/operations/runs/{run_id}",
    }
)
_GENERIC_ROUTE = GENERIC_ROUTE
_CREDENTIAL_TEST_ROUTE = "/v1/settings/credentials/test"
_ACOUSTID_LINK_PREFIX = "/v1/settings/acoustid/link"
_ACOUSTID_LINK_ROUTES = frozenset(
    f"{_ACOUSTID_LINK_PREFIX}/{action}" for action in ("start", "poll", "cancel")
)


async def _lane_arguments(request: Request, route: str) -> dict[str, Any] | None:
    """The arguments of a laned operation's request: the files its lane compares.

    A dedicated route's JSON body is its operation's arguments (the parity tests keep them the
    same); the generic route's are its ``arguments``. Path parameters are added. ``None`` when the
    body is not a JSON object (the request is refused by its own validation then).
    """

    try:
        body = await request.body()
        document = json.loads(body.decode("utf-8")) if body else {}
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(document, dict):
        return None
    if route == _GENERIC_ROUTE:
        inner = document.get("arguments")
        document = inner if isinstance(inner, dict) else {}
    return {**document, **{str(key): value for key, value in request.path_params.items()}}


def _route_operation(registry: ActivityRegistry, method: str, route: str, request: Request) -> str:
    """The catalog operation a request runs (its dotted name), else ``METHOD /route``."""

    if route == _GENERIC_ROUTE:
        return str(request.path_params.get("operation", route))
    # 0.7.69: the shared route -> operation map names the 31 routes whose path does not spell
    # their operation too (they showed as "METHOD /route" in system.activity).
    operation = route_operation(method, route, registry.operations())
    return operation if operation is not None else f"{method} {route}"


def create_api_app(
    service: AutomationService,
    *,
    api_token: str | None = None,
    tokens: ApiTokens | None = None,
    browser_review: Any | None = None,
) -> FastAPI:
    """Build an API bound by the caller to loopback with bearer authentication.

    ``tokens`` carries the full-access token and the optional playback-only token; ``api_token``
    alone is the full-access token.
    """

    if tokens is None:
        if api_token is None:
            raise ValueError("An API token is required.")
        token = api_token.strip()
        if len(token) < 8:
            raise ValueError("The API token must contain at least eight characters.")
        tokens = ApiTokens(full=token, full_source="argument")
    accepted = tokens
    # The service's registry; a test double without one gets a registry of its own.
    registered = getattr(service, "activity", None)
    activity = registered if isinstance(registered, ActivityRegistry) else ActivityRegistry()
    status_workers = CapacityLimiter(2)
    version_warning_sent = False
    check_request = request_checker()

    async def authorize(
        request: Request, authorization: Annotated[str | None, Header()] = None
    ) -> AsyncIterator[None]:
        """Bearer authentication, the token's scope, and the request's activity.

        An async dependency: it runs on the server's event loop, so a status probe never waits for a
        worker thread a long write occupies.
        """

        nonlocal version_warning_sent
        presented = (
            authorization[len("Bearer ") :]
            if authorization is not None and authorization.startswith("Bearer ")
            else None
        )
        scope = None if presented is None else accepted.scope_of(presented)
        if scope is None:
            raise HTTPException(status_code=401, detail="Valid bearer token required.")
        route = getattr(request.scope.get("route"), "path", request.url.path)
        method = request.method.upper()
        allowed = scope_allows_route(scope, method, route) or (
            route == _GENERIC_ROUTE
            and scope_allows_operation(scope, str(request.path_params.get("operation", "")))
        )
        if not allowed:
            raise HTTPException(
                status_code=403,
                detail={
                    "error": "token_scope_refused",
                    "scope": scope,
                    "message": (
                        f"The {scope} token may not call {method} {route}; it is limited to "
                        "playback, Plex track links, status and readiness."
                    ),
                },
            )
        check_installation_admission()
        current = request.headers.getlist(DESKTOP_WRITER_HEADER)
        previous = request.headers.getlist(PREVIOUS_WRITER_HEADER)
        names = current or previous
        binding = names[0] if names else None
        if binding is not None and (
            scope != "full"
            or len(current) > 1
            or len(previous) > 1
            or (current and previous and current != previous)
            or binding != held_server_binding(getattr(service, "writer_lease", None))
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "desktop_writer_changed",
                    "message": "The background server no longer holds the requested writer lease.",
                },
            )
        request.state.desktop_writer_bound = binding is not None
        await check_request(request, route)
        if route in _PROBE_ROUTES and method == "GET":
            yield
            return
        operation = _route_operation(activity, method, route, request)
        # The desktop and forwarded terminal calls bind to the verified writer.
        # Check before registering work, refreshing a lane, or recording a run.
        if binding is not None and method != "GET" and operation not in COMPATIBLE_READS:
            versions = request.headers.getlist(DESKTOP_VERSION_HEADER)
            if versions != [__version__]:
                peer = None if not versions else versions[0] if len(versions) == 1 else ""
                message = version_refusal(peer, from_desktop=True)
                if not version_warning_sent:
                    version_warning_sent = True
                    logging.getLogger(__name__).warning(message)
                raise HTTPException(
                    status_code=409,
                    detail={"error": "desktop_version_mismatch", "message": message},
                )
        arguments = None
        if activity.lane_of(operation) is not None:
            # 0.7.78: the lane check compares the files the request names; the cached
            # research_lane_concurrent is refreshed on a worker thread, never on the event loop.
            arguments = await _lane_arguments(request, route)
            policy = activity.lanes
            if policy is not None:
                await anyio.to_thread.run_sync(policy.refresh)
        with activity.track(operation, transport="http", arguments=arguments) as activity_id:
            _REQUEST_ACTIVITY.set((activity, activity_id))
            yield

    secured = Depends(authorize)
    app = FastAPI(
        title="BeatNeat API",
        version=__version__,
        description="Local, safety-gated automation API. Media writes require preview identifiers.",
    )
    app.router.route_class = _WorkingRoute

    @app.exception_handler(RequestValidationError)
    async def credential_request_validation(
        request: Request, error: RequestValidationError
    ) -> JSONResponse:
        route_path = getattr(request.scope.get("route"), "path", None)
        operation = request.path_params.get("operation") if route_path == _GENERIC_ROUTE else None
        if route_path == _CREDENTIAL_TEST_ROUTE or operation == CREDENTIAL_TEST_OPERATION:
            message = CREDENTIAL_TEST_INPUT_ERROR
        elif route_path in _ACOUSTID_LINK_ROUTES or operation in ACOUSTID_LINK_OPERATIONS:
            message = ACOUSTID_LINK_INPUT_ERROR
        else:
            message = None
        if message is not None:
            # A caller could mistakenly send a key. The framework's default includes raw input.
            return JSONResponse(
                status_code=422,
                content={"detail": [{"loc": ["body"], "msg": message, "type": "value_error"}]},
            )
        if route_path and route_path != _GENERIC_ROUTE:
            for problem in error.errors():
                location = problem["loc"]
                if problem["type"] == "missing" and len(location) == 2 and location[0] == "body":
                    name = route_operation(request.method, route_path, activity.operations())
                    if name and call_value(name, location[1]):
                        return JSONResponse(
                            status_code=400, content={"detail": required_value_message(location[1])}
                        )
        return await request_validation_exception_handler(request, error)

    # 0.7.48: a media write the transaction refused or rolled back is a structured 409 on every
    # route (the generic invoke and the dedicated routes), never an unhandled 500.
    async def media_write_error(_request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": media_write_error_detail(exc)})

    app.add_exception_handler(MetadataMutationError, media_write_error)
    app.add_exception_handler(BulkMetadataMutationError, media_write_error)

    # 0.8.37 (part LA): a cover write, a duplicate removal, a lossless conversion or a folder-art
    # move the transaction refused or rolled back is a structured 409 with its code
    # (artwork_write_failed, duplicate_removal_refused, lossless_conversion_refused,
    # folder_art_refused) on every route, never an unhandled 500 (automation/transaction_refusals).
    async def transaction_refused(_request: Request, exc: Exception) -> JSONResponse:
        detail = transaction_refusal_detail(exc) or {
            "error": "transaction_refused",
            "message": str(exc),
        }
        return JSONResponse(status_code=TRANSACTION_REFUSAL_STATUS, content={"detail": detail})

    for transaction_error in TRANSACTION_ERRORS:
        app.add_exception_handler(transaction_error, transaction_refused)

    # 0.7.73: a filename-only rename that refused, or rolled back what it moved, is a structured
    # 409 with its code on every route, never an unhandled 500 (for example a rename onto a removed
    # duplicate copy's name).
    async def filename_rename_error(_request: Request, exc: Exception) -> JSONResponse:
        detail = (
            exc.document()
            if isinstance(exc, FilenameRenameError)
            else {"error": "filename_rename_refused", "message": str(exc)}
        )
        return JSONResponse(status_code=409, content={"detail": detail})

    app.add_exception_handler(FilenameRenameError, filename_rename_error)

    # 0.7.69: a write this server cannot run now (another process holds the writer lease, startup
    # recovery is running, or the server is draining) is a 503 with Retry-After and the code,
    # never an unhandled 500.
    async def writer_unavailable(_request: Request, exc: Exception) -> JSONResponse:
        retry = int(getattr(exc, "retry_after_seconds", 20))
        readiness = getattr(service, "writer_readiness", None)
        detail = {
            "error": str(getattr(exc, "code", "writer_lease_unavailable")),
            "message": str(exc),
            "retry_after_seconds": retry,
            "writer": None if readiness is None else readiness.document(),
        }
        return JSONResponse(
            status_code=503, content={"detail": detail}, headers={"Retry-After": str(retry)}
        )

    app.add_exception_handler(WriterLeaseUnavailableError, writer_unavailable)
    app.add_exception_handler(InstallationChangedError, writer_unavailable)

    # 0.7.78: an operation its lane cannot take now (a write on the same files, or the other
    # lane busy with research_lane_concurrent off) is a 409 with Retry-After and the code.
    async def lane_unavailable(_request: Request, exc: Exception) -> JSONResponse:
        detail: dict[str, Any] = (
            exc.document()
            if isinstance(exc, LaneUnavailableError)
            else {"error": "lane_unavailable", "message": str(exc)}
        )
        retry = int(detail.get("retry_after_seconds") or 30)
        detail["lanes"] = activity.snapshot().get("lanes")
        return JSONResponse(
            status_code=409, content={"detail": detail}, headers={"Retry-After": str(retry)}
        )

    app.add_exception_handler(LaneUnavailableError, lane_unavailable)

    # 0.7.72 part C: an update check that could not complete for a cause the user can act on
    # (the GitHub token was refused, GitHub's rate limit, a token that cannot be read on this
    # computer) names it: 502 for GitHub's answer, 503 for the local credential, never a 500.
    # 0.8.34 (part SC): GitHub unreachable, an outage, a refused redirect (the repository is
    # not public yet) or another HTTP error is 503 update_check_unavailable, also never a 500.
    # The message is a fixed sentence; it never contains the token.
    async def update_check_unavailable(_request: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, UpdateCheckError):
            raise exc
        return JSONResponse(status_code=exc.http_status, content={"detail": exc.document()})

    app.add_exception_handler(UpdateCheckError, update_check_unavailable)

    # 0.8.x (unreleased; part H): a backup cleanup plan that cannot be proved safe, has gone
    # stale or was asked for with wrong arguments is a structured 400 on every route (the error,
    # its reason, a plain message and next steps), never an unhandled 500.
    async def backup_plan_refused(_request: Request, exc: Exception) -> JSONResponse:
        detail = (
            exc.document()
            if isinstance(exc, BackupRetentionError)
            else {"error": "backup_plan_refused", "message": str(exc)}
        )
        return JSONResponse(status_code=400, content={"detail": detail})

    app.add_exception_handler(BackupRetentionError, backup_plan_refused)

    # 0.8.62 (T0913): a decision whose precondition no longer holds records nothing: 409
    # review_changed with the plain message, on every route.
    async def review_changed(_request: Request, exc: Exception) -> JSONResponse:
        detail = (
            exc.document()
            if isinstance(exc, ReviewChanged)
            else {"error": "review_changed", "message": str(exc)}
        )
        return JSONResponse(status_code=409, content={"detail": detail})

    app.add_exception_handler(ReviewChanged, review_changed)

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, Any]:
        """Process liveness: no database, no lock, answered on the event loop.

        It never reads ``system.status`` (a full database copy and integrity check), so a client can
        tell a busy server from a stopped one.
        """

        return {
            "status": "alive",
            "application": "BeatNeat",
            "application_version": __version__,
            "interface_version": AutomationService.interface_version,
            **activity.process_document(),
        }

    @app.get("/v1/status/busy", tags=["system"], dependencies=[secured])
    async def status_busy() -> dict[str, Any]:
        """Readiness: what runs now, the writer lease and the worker threads in use.

        Answered on the event loop without a database read or a lock a write holds.
        """

        return {
            **service.system_activity(),
            "worker_threads": _worker_threads(),
            "application_version": __version__,
            "desktop_writer_binding": held_server_binding(getattr(service, "writer_lease", None)),
            "desktop_review_acquisition": getattr(
                getattr(service, "writer_lease", None), "acquired_count", None
            ),
            # 0.8.62 (T0913): Review in a browser's listener and session counts (no database).
            "browser_review": (
                None if browser_review is None else browser_review.listener_document()
            ),
        }

    @app.get("/v1/system/activity", tags=["system"], dependencies=[secured])
    async def system_activity() -> dict[str, Any]:
        """The same document as ``/v1/status/busy`` (catalog operation ``system.activity``)."""

        return {**service.system_activity(), "worker_threads": _worker_threads()}

    # Health reads do not wait for the workers running batch operations.
    status_workers = anyio.CapacityLimiter(2)

    @app.get("/v1/system/status", tags=["system"], dependencies=[secured])
    async def system_status(
        integrity_check: bool = False, full_integrity_check: bool = False
    ) -> dict[str, Any]:
        """Health without waiting for running work. Both optional SQLite checks are read-only.

        The summary uses separate worker capacity for its local key and executable checks.
        It can answer while the general worker pool is busy.
        """

        if integrity_check or full_integrity_check:
            return await anyio.to_thread.run_sync(
                lambda: service.system_status(
                    integrity_check=integrity_check, full_integrity_check=full_integrity_check
                )
            )
        return await anyio.to_thread.run_sync(service.system_status, limiter=status_workers)

    @app.post("/v1/system/drain", tags=["system"], dependencies=[secured])
    def system_drain(request: DrainRequest) -> dict[str, Any]:
        """Drain this server for a restart (``system.drain``)."""

        return _refusals_as_400(
            lambda: service.drain_writes(
                exit_when_drained=request.exit_when_drained,
                wait_seconds=request.wait_seconds,
                reason=request.reason,
                stop_runs=request.stop_runs,
            )
        )

    @app.post("/v1/system/drain/cancel", tags=["system"], dependencies=[secured])
    def system_drain_cancel() -> dict[str, Any]:
        """Accept writes again (``system.drain.cancel``)."""

        return _refusals_as_400(service.cancel_drain)

    @app.post("/v1/system/take-writing", tags=["system"], dependencies=[secured])
    def system_take_writing(request: TakeWritingRequest) -> dict[str, Any]:
        """Take writing now when no other process writes (``system.take_writing``, 0.8.59)."""

        return _refusals_as_400(lambda: service.take_writing(wait_seconds=request.wait_seconds))

    @app.get("/v1/capabilities", tags=["system"], dependencies=[secured])
    def capabilities() -> dict[str, Any]:
        """List automation operations, safety classifications and platform limits."""
        return service.capabilities()

    @app.get("/v1/system/sqlite-status", tags=["system"], dependencies=[secured])
    def system_sqlite_status() -> dict[str, Any]:
        """The running SQLite, the bundled package, the latest known and an update staged for the
        next start; no network request."""

        return service.sqlite_status()

    @app.get("/v1/system/update-status", tags=["system"], dependencies=[secured])
    def system_update_status() -> dict[str, Any]:
        """The scheduled update checks' state, without contacting GitHub."""

        return service.update_status()

    @app.get("/v1/system/media-formats", tags=["system"], dependencies=[secured])
    def media_formats() -> dict[str, Any]:
        """List the natively supported audio formats and their integrity checks."""

        return service.media_formats()

    # Plugins that propose: system.plugins.* (automation/plugin_operations.py).
    @app.get("/v1/system/plugins/list", tags=["system"], dependencies=[secured])
    def system_plugins_list() -> dict[str, Any]:
        """The installed plugins and whether plugins can run here; read-only."""

        return _refusals_as_400(service.plugins_list)

    @app.get("/v1/system/plugins/get", tags=["system"], dependencies=[secured])
    def system_plugins_get(plugin_id: str) -> dict[str, Any]:
        """One installed plugin with its permissions, limits and recent journal; read-only."""

        return _refusals_as_400(lambda: service.plugins_get(plugin_id))

    @app.get("/v1/system/plugins/journal", tags=["system"], dependencies=[secured])
    def system_plugins_journal(
        plugin_id: str | None = None, limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        """The append-only plugin journal, newest first; read-only."""

        return _refusals_as_400(
            lambda: service.plugins_journal(plugin_id=plugin_id, limit=limit, offset=offset)
        )

    @app.post("/v1/system/plugins/install/preview", tags=["system"], dependencies=[secured])
    def system_plugins_install_preview(request: PluginInstallPreviewRequest) -> dict[str, Any]:
        """Check a package; name the plugin, its version and every permission; no change."""

        return _refusals_as_400(
            lambda: service.plugins_install_preview(
                Path(request.package_path), grants=request.grants
            )
        )

    @app.post("/v1/system/plugins/install/execute", tags=["system"], dependencies=[secured])
    def system_plugins_install_execute(request: PluginInstallExecuteRequest) -> dict[str, Any]:
        """Install exactly what the preview showed (its confirmation_id)."""

        return _refusals_as_400(
            lambda: service.plugins_install_execute(
                Path(request.package_path),
                grants=request.grants,
                confirmation_id=request.confirmation_id,
            )
        )

    @app.post("/v1/system/plugins/update/preview", tags=["system"], dependencies=[secured])
    def system_plugins_update_preview(request: PluginUpdatePreviewRequest) -> dict[str, Any]:
        """Check a newer version and show the permission changes; no change."""

        return _refusals_as_400(
            lambda: service.plugins_update_preview(
                request.plugin_id, Path(request.package_path), grants=request.grants
            )
        )

    @app.post("/v1/system/plugins/update/execute", tags=["system"], dependencies=[secured])
    def system_plugins_update_execute(request: PluginUpdateExecuteRequest) -> dict[str, Any]:
        """Update exactly what the preview showed (its confirmation_id)."""

        return _refusals_as_400(
            lambda: service.plugins_update_execute(
                request.plugin_id,
                Path(request.package_path),
                grants=request.grants,
                confirmation_id=request.confirmation_id,
            )
        )

    @app.post("/v1/system/plugins/enable", tags=["system"], dependencies=[secured])
    def system_plugins_enable(request: PluginIdRequest) -> dict[str, Any]:
        """Check the plugin's trust again, then enable it."""

        return _refusals_as_400(lambda: service.plugins_enable(request.plugin_id))

    @app.post("/v1/system/plugins/disable", tags=["system"], dependencies=[secured])
    def system_plugins_disable(request: PluginIdRequest) -> dict[str, Any]:
        """Disable the plugin; everything it has stays."""

        return _refusals_as_400(lambda: service.plugins_disable(request.plugin_id))

    @app.post("/v1/system/plugins/permissions/preview", tags=["system"], dependencies=[secured])
    def system_plugins_permissions_preview(
        request: PluginPermissionsPreviewRequest,
    ) -> dict[str, Any]:
        """Show a plugin's permissions after a change, in plain words; no change."""

        return _refusals_as_400(
            lambda: service.plugins_permissions_preview(request.plugin_id, list(request.grants))
        )

    @app.post("/v1/system/plugins/permissions/set", tags=["system"], dependencies=[secured])
    def system_plugins_permissions_set(request: PluginPermissionsSetRequest) -> dict[str, Any]:
        """Set the previewed permissions; a revoke alone needs no confirmation."""

        return _refusals_as_400(
            lambda: service.plugins_permissions_set(
                request.plugin_id,
                list(request.grants),
                confirmation_id=request.confirmation_id,
            )
        )

    @app.post("/v1/system/plugins/remove/preview", tags=["system"], dependencies=[secured])
    def system_plugins_remove_preview(request: PluginIdRequest) -> dict[str, Any]:
        """Show where the package goes and how many proposals wait; no change."""

        return _refusals_as_400(lambda: service.plugins_remove_preview(request.plugin_id))

    @app.post("/v1/system/plugins/remove/execute", tags=["system"], dependencies=[secured])
    def system_plugins_remove_execute(request: PluginRemoveExecuteRequest) -> dict[str, Any]:
        """Move the package to managed recovery; withdraw or keep its proposals."""

        return _refusals_as_400(
            lambda: service.plugins_remove_execute(
                request.plugin_id, confirmation_id=request.confirmation_id
            )
        )

    @app.get("/v1/system/plugins/sandbox/preview", tags=["system"], dependencies=[secured])
    def system_plugins_sandbox_preview() -> dict[str, Any]:
        """Show the plugin AppContainer profiles and the runtime folder; no change."""

        return _refusals_as_400(service.plugins_sandbox_preview)

    @app.post("/v1/system/plugins/sandbox/remove", tags=["system"], dependencies=[secured])
    def system_plugins_sandbox_remove(request: PluginSandboxRemoveRequest) -> dict[str, Any]:
        """Remove the plugin sandbox as previewed; say what was removed."""

        return _refusals_as_400(
            lambda: service.plugins_sandbox_remove(confirmation_id=request.confirmation_id)
        )

    # 0.7.78: durable asynchronous operation runs (automation/runs.py).
    @app.post("/v1/operations/runs/submit", tags=["operations"], dependencies=[secured])
    def operation_runs_submit(request: RunSubmitRequest) -> dict[str, Any]:
        """Run an operation asynchronously: its run_id at once, its result kept server-side.

        The operation is admitted as its direct call would be (503 while the server is
        read-only, recovering or draining); a busy lane queues it. Poll GET
        /v1/operations/runs/{run_id}; the run, its items and its result survive the client and
        a server restart.
        """

        return _refusals_as_400(
            lambda: service.submit_operation_run(
                request.operation, request.arguments, transport="http"
            )
        )

    # The desktop writer handoff authenticates against the live local lease. It is not a
    # public operation argument and has no equivalent for unbound automation clients.
    @app.post(
        "/v1/desktop/review/requests/{request_id}", dependencies=[secured], include_in_schema=False
    )
    def desktop_review_submit(
        request_id: str, request: DesktopReviewRunRequest, http: Request
    ) -> dict[str, Any]:
        if not http.state.desktop_writer_bound:
            raise HTTPException(status_code=403, detail="A bound desktop writer is required.")
        return _refusals_as_400(
            lambda: service.submit_desktop_review_run(
                request.operation,
                request.arguments,
                request_id=request_id,
                writer_acquisition=request.writer_acquisition,
            )
        )

    @app.get(
        "/v1/desktop/review/requests/{request_id}", dependencies=[secured], include_in_schema=False
    )
    def desktop_review_request_status(request_id: str, http: Request) -> dict[str, Any]:
        if not http.state.desktop_writer_bound:
            raise HTTPException(status_code=403, detail="A bound desktop writer is required.")
        return _refusals_as_400(lambda: service.operation_runs.desktop_request(request_id))

    @app.get("/v1/operations/runs", tags=["operations"], dependencies=[secured])
    def operation_runs_list(
        status: Annotated[str | None, Query(max_length=128)] = None,
        operation: Annotated[str | None, Query(max_length=128)] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        """The kept operation runs, newest first (status: comma-separated, or active)."""

        return _refusals_as_400(
            lambda: service.list_operation_runs(
                status=status, operation=operation, limit=limit, offset=offset
            )
        )

    @app.get("/v1/operations/runs/{run_id}", tags=["operations"], dependencies=[secured])
    def operation_runs_get(
        run_id: str,
        items_offset: Annotated[int, Query(ge=0)] = 0,
        items_limit: Annotated[int, Query(ge=0, le=1000)] = 100,
        wait_seconds: Annotated[float, Query(ge=0.0, le=300.0)] = 0.0,
    ) -> dict[str, Any]:
        """One run: status, progress (done, total, percent, eta_seconds), a page of its items, its
        result or error."""

        return _refusals_as_400(
            lambda: service.get_operation_run(
                run_id,
                items_offset=items_offset,
                items_limit=items_limit,
                wait_seconds=wait_seconds,
            )
        )

    @app.post("/v1/operations/runs/{run_id}/cancel", tags=["operations"], dependencies=[secured])
    def operation_runs_cancel(
        run_id: str, paused_segment: Annotated[int | None, Query(ge=1)] = None
    ) -> dict[str, Any]:
        """Cancel a run: end it at its next safe boundary (a queued or paused run at once) and
        discard its progress and saved position (0.8.61; to keep them, pause). Supply
        paused_segment to end only the paused segment you observed."""

        return _refusals_as_400(
            lambda: service.cancel_operation_run(run_id, paused_segment=paused_segment)
        )

    @app.post("/v1/operations/runs/{run_id}/pause", tags=["operations"], dependencies=[secured])
    def operation_runs_pause(run_id: str) -> dict[str, Any]:
        """Pause a run at its next safe boundary and keep its progress; operations.runs.resume
        (Continue) goes on, after a restart too."""

        return _refusals_as_400(lambda: service.pause_operation_run(run_id))

    @app.post(
        "/v1/operations/runs/{run_id}/stop",
        tags=["operations"],
        dependencies=[secured],
        deprecated=True,
    )
    def operation_runs_stop(run_id: str) -> dict[str, Any]:
        """Deprecated: an alias of pause, kept for older clients."""

        return _refusals_as_400(lambda: service.stop_operation_run(run_id))

    @app.post("/v1/operations/runs/{run_id}/resume", tags=["operations"], dependencies=[secured])
    def operation_runs_resume(run_id: str, request: RunResumeRequest) -> dict[str, Any]:
        """Continue (resume) a paused run (an interrupted one as a new run) with the items left."""

        return _refusals_as_400(
            lambda: service.resume_operation_run(run_id, arguments=request.arguments)
        )

    @app.post("/v1/operations/{operation}", tags=["operations"], dependencies=[secured])
    def invoke(operation: str, request: OperationRequest, response: Response) -> dict[str, Any]:
        if operation == "library.genres.lastfm.review":
            response.headers["Cache-Control"] = "no-store"
        try:
            return service.invoke(operation, request.arguments)
        except LetterRepairChanged as exc:
            raise HTTPException(status_code=409, detail=exc.document()) from exc
        except BackupRetentionError as exc:
            # 0.8.x (unreleased; part H): a refused backup cleanup plan is a structured 400.
            raise HTTPException(status_code=400, detail=exc.document()) from exc
        except ValueError as exc:
            raise _bad_request(exc) from exc

    @app.get("/v1/library/roots", tags=["library"], dependencies=[secured])
    def list_roots() -> dict[str, Any]:
        return service.list_roots()

    @app.post("/v1/library/roots", tags=["library"], dependencies=[secured])
    def add_root(request: RootRequest) -> dict[str, Any]:
        return service.add_root(request.path, recursive=request.recursive)

    @app.delete("/v1/library/roots", tags=["library"], dependencies=[secured])
    def remove_root(path: Path) -> dict[str, Any]:
        return service.remove_root(path)

    @app.get("/v1/library/inventory", tags=["library"], dependencies=[secured])
    def inventory(
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
        sort_column: Annotated[int, Query(ge=0, le=18)] = 0,
        descending: bool = False,
        active_roots_only: bool = True,
        pipeline: Annotated[str, Query(max_length=40)] = "all",
        text: Annotated[str, Query(max_length=200)] = "",
        formats: Annotated[list[str] | None, Query(max_length=16)] = None,
        view: Annotated[str, Query(max_length=40)] = "all",
        quality: Annotated[str, Query(max_length=20)] = "any",
        genre: Annotated[str | None, Query(max_length=1024)] = None,
        year: int | None = None,
        need: Annotated[str | None, Query(max_length=40)] = None,
        plex: Annotated[str, Query(max_length=20)] = "any",
        recent_changes_days: Annotated[int | None, Query(ge=1, le=365)] = None,
        recent_changes_include_outside: bool | None = None,
        include_needs: bool = False,
        include_view_counts: bool = False,
    ) -> dict[str, Any]:
        """Page inventory; ``pipeline`` is a Library filter value such as ``damaged_source``,
        ``text`` the Library's search (title, artist, album, file name and path) and ``formats``
        the Format filter's file extensions. Compose these with a built-in view and facets.
        `need` accepts `similar_audio` and `incomplete_album` for indexed findings.
        `include_needs` includes the indexed issues and the `similar_tracks` count.
        """

        try:
            return service.list_inventory(
                limit=limit,
                offset=offset,
                sort_column=sort_column,
                descending=descending,
                active_roots_only=active_roots_only,
                pipeline=pipeline,
                text=text,
                formats=formats,
                view=view,
                quality=quality,
                genre=genre,
                year=year,
                need=need,
                plex=plex,
                recent_changes_days=recent_changes_days,
                recent_changes_include_outside=recent_changes_include_outside,
                include_needs=include_needs,
                include_view_counts=include_view_counts,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/library/selection/summary", tags=["library"], dependencies=[secured])
    def library_selection_summary(request: SelectionRequest) -> dict[str, Any]:
        """Compare indexed tags and totals for selected songs."""
        return _refusals_as_400(
            lambda: service.invoke(
                "library.selection.summary", request.model_dump(exclude_none=True)
            )
        )

    @app.get("/v1/library/inventory/item", tags=["library"], dependencies=[secured])
    def inventory_item(path: Path) -> dict[str, Any]:
        """Read one inventory record, including ``recording_check_pending``."""
        return service.get_inventory(path)

    @app.post("/v1/library/paths/resolve", tags=["library"], dependencies=[secured])
    def library_paths_resolve(request: PathsResolveRequest) -> dict[str, Any]:
        """Current or former file paths to the files' current paths (read-only)."""

        return _refusals_as_400(lambda: service.resolve_library_paths(request.paths))

    @app.get("/v1/library/pipeline-summary", tags=["library"], dependencies=[secured])
    def pipeline_summary(active_roots_only: bool = True) -> dict[str, Any]:
        """Return scope-bound outcomes whose categories sum to the inventory total."""

        return service.pipeline_summary(active_roots_only=active_roots_only)

    @app.post("/v1/library/scan", tags=["library"], dependencies=[secured])
    def scan(request: ScanRequest) -> dict[str, Any]:
        """Scan or rescan roots/files, detecting new, changed, and missing inventory entries."""

        return service.scan(
            roots=request.roots,
            selected_files=request.selected_files,
            recursive=request.recursive,
        )

    @app.get("/v1/library/jobs", tags=["library"], dependencies=[secured])
    def jobs(limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> dict[str, Any]:
        return service.list_jobs(limit=limit)

    @app.post("/v1/library/jobs/{job_id}/resume", tags=["library"], dependencies=[secured])
    def resume_job(job_id: str) -> dict[str, Any]:
        return service.resume_job(job_id)

    @app.post("/v1/library/fingerprint", tags=["library"], dependencies=[secured])
    def fingerprint(request: SelectedFilesRequest) -> dict[str, Any]:
        return service.fingerprint(request.paths)

    @app.post("/v1/library/fingerprint/missing", tags=["library"], dependencies=[secured])
    def fingerprint_missing(request: FingerprintMissingRequest) -> dict[str, Any]:
        """Fingerprint every Library file never fingerprinted, in lane-admitted chunks; best
        submitted as an operation run (``operations.runs.submit``)."""

        return _refusals_as_400(
            lambda: service.invoke("library.fingerprint.missing", _operation_arguments(request))
        )

    @app.get("/v1/library/checkup/summary", tags=["library"], dependencies=[secured])
    def library_checkup_summary() -> dict[str, Any]:
        return service.library_checkup_summary()

    @app.post("/v1/library/checkup/run", tags=["library"], dependencies=[secured])
    def run_library_checkup(request: LibraryCheckupRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.run_library_checkup(checks=request.checks, deep=request.deep)
        )

    @app.post("/v1/library/coverage/audit", tags=["library"], dependencies=[secured])
    def coverage_audit(request: CoverageAuditRequest) -> dict[str, Any]:
        """Walk the library roots and report supported files missing from the Library, rows whose
        files are gone, and the library.scan to run (read-only; best submitted as an operation run,
        which stops between folders)."""

        return _refusals_as_400(
            lambda: service.invoke("library.coverage.audit", _operation_arguments(request))
        )

    @app.post("/v1/library/audio-quality/analyze", tags=["library"], dependencies=[secured])
    def audio_quality_analyze(request: AudioQualityAnalyzeRequest) -> dict[str, Any]:
        """Analyse selected audio files now and store their audio-quality profiles."""

        return _refusals_as_400(
            lambda: service.invoke("library.audio_quality.analyze", _operation_arguments(request))
        )

    @app.post("/v1/library/audio-quality/missing", tags=["library"], dependencies=[secured])
    def audio_quality_missing(request: AudioQualityMissingRequest) -> dict[str, Any]:
        """Analyse every file of a scope without a current audio-quality profile, in lane-admitted
        chunks; best as an operation run."""

        return _refusals_as_400(
            lambda: service.invoke("library.audio_quality.missing", _operation_arguments(request))
        )

    @app.post("/v1/library/tempo-key/measure", tags=["library"], dependencies=[secured])
    def tempo_key_measure(request: TempoKeyMeasureRequest) -> dict[str, Any]:
        """Estimate BPM and opening musical key without writing tags."""
        return _refusals_as_400(
            lambda: service.invoke("library.tempo_key.measure", _operation_arguments(request))
        )

    @app.post("/v1/library/tempo-key/preview", tags=["library"], dependencies=[secured])
    def tempo_key_preview(request: TempoKeyPreviewRequest) -> dict[str, Any]:
        """Preview the exact policy-allowed BPM and key tag changes."""
        return _refusals_as_400(
            lambda: service.invoke("library.tempo_key.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/tempo-key/execute", tags=["library"], dependencies=[secured])
    def tempo_key_execute(request: TempoKeyExecuteRequest) -> dict[str, Any]:
        """Write BPM and key from the exact confirmed preview."""
        return _refusals_as_400(
            lambda: service.invoke("library.tempo_key.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/tempo-key/batch/plan", tags=["library"], dependencies=[secured])
    def tempo_key_batch_plan(request: TempoKeyBatchScopeRequest) -> dict[str, Any]:
        """Count tracks before starting a tempo and key measurement run."""
        return _refusals_as_400(
            lambda: service.invoke("library.tempo_key.batch.plan", _operation_arguments(request))
        )

    @app.post("/v1/library/tempo-key/batch/measure", tags=["library"], dependencies=[secured])
    def tempo_key_batch_measure(request: TempoKeyBatchScopeRequest) -> dict[str, Any]:
        """Start a counted, resumable tempo and key measurement run."""
        return _refusals_as_400(
            lambda: service.invoke("library.tempo_key.batch.measure", _operation_arguments(request))
        )

    @app.post("/v1/library/tempo-key/batch/results", tags=["library"], dependencies=[secured])
    def tempo_key_batch_results(request: TempoKeyBatchResultsRequest) -> dict[str, Any]:
        """Read a page of measured values and allowed suggestions from a run."""
        return _refusals_as_400(
            lambda: service.invoke("library.tempo_key.batch.results", _operation_arguments(request))
        )

    @app.post("/v1/library/mood/help", tags=["library"], dependencies=[secured])
    def mood_help() -> dict[str, Any]:
        """Read the held-out accuracy, coverage and local mood labels."""
        return _refusals_as_400(lambda: service.invoke("library.mood.help"))

    @app.post("/v1/library/mood/preview", tags=["library"], dependencies=[secured])
    def mood_preview(request: TempoKeyPreviewRequest) -> dict[str, Any]:
        """Preview an eligible empty mood and show held-out accuracy."""
        return _refusals_as_400(
            lambda: service.invoke("library.mood.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/mood/execute", tags=["library"], dependencies=[secured])
    def mood_execute(request: TempoKeyExecuteRequest) -> dict[str, Any]:
        """Fill one empty mood tag from the exact confirmed preview."""
        return _refusals_as_400(
            lambda: service.invoke("library.mood.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/mood/batch/plan", tags=["library"], dependencies=[secured])
    def mood_batch_plan(request: TempoKeyBatchScopeRequest) -> dict[str, Any]:
        """Count tracks before starting a local mood measurement run."""
        return _refusals_as_400(
            lambda: service.invoke("library.mood.batch.plan", _operation_arguments(request))
        )

    @app.post("/v1/library/mood/batch/measure", tags=["library"], dependencies=[secured])
    def mood_batch_measure(request: TempoKeyBatchScopeRequest) -> dict[str, Any]:
        """Start a counted, resumable local mood measurement run."""
        return _refusals_as_400(
            lambda: service.invoke("library.mood.batch.measure", _operation_arguments(request))
        )

    @app.post("/v1/library/mood/batch/results", tags=["library"], dependencies=[secured])
    def mood_batch_results(request: TempoKeyBatchResultsRequest) -> dict[str, Any]:
        """Read a page of measured values and allowed suggestions from a run."""
        return _refusals_as_400(
            lambda: service.invoke("library.mood.batch.results", _operation_arguments(request))
        )

    @app.post("/v1/library/mood/readings", tags=["library"], dependencies=[secured])
    def mood_readings(request: MoodReadingsQuery) -> dict[str, Any]:
        """Read the saved mood readings in large pages, grouped by what is left to do."""
        return _refusals_as_400(
            lambda: service.invoke("library.mood.readings", _operation_arguments(request))
        )

    @app.post("/v1/library/mood/batch/preview", tags=["library"], dependencies=[secured])
    def mood_batch_preview(request: MoodBatchPreviewRequest) -> dict[str, Any]:
        """Preview the suggested mood tags for selected songs with a saved reading."""
        return _refusals_as_400(
            lambda: service.invoke("library.mood.batch.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/mood/batch/execute", tags=["library"], dependencies=[secured])
    def mood_batch_execute(request: TempoKeyBatchExecuteRequest) -> dict[str, Any]:
        """Write the mood tags of the confirmed preview as one run."""
        return _refusals_as_400(
            lambda: service.invoke("library.mood.batch.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/mood/batch/writes", tags=["library"], dependencies=[secured])
    def mood_batch_writes(request: TagBatchWritesQuery) -> dict[str, Any]:
        """List the last batches of mood tags and what of them can still be undone."""
        return _refusals_as_400(
            lambda: service.invoke("library.mood.batch.writes", _operation_arguments(request))
        )

    @app.post("/v1/library/mood/batch/undo", tags=["library"], dependencies=[secured])
    def mood_batch_undo(request: TagBatchUndoRequest) -> dict[str, Any]:
        """Undo the mood tags one run wrote, or some of its songs, newest first, as a run."""
        return _refusals_as_400(
            lambda: service.invoke("library.mood.batch.undo", _operation_arguments(request))
        )

    @app.post("/v1/review/mood/list", tags=["review"], dependencies=[secured])
    def review_mood_list(request: MoodReviewList) -> dict[str, Any]:
        """Read one page of local mood observations."""
        return _refusals_as_400(
            lambda: service.invoke("review.mood.list", _operation_arguments(request))
        )

    @app.post("/v1/review/mood/get", tags=["review"], dependencies=[secured])
    def review_mood_get(request: MoodReviewTrack) -> dict[str, Any]:
        """Read the measurements and confirmed bands for an inventory track."""
        return _refusals_as_400(
            lambda: service.invoke("review.mood.get", _operation_arguments(request))
        )

    @app.post("/v1/review/mood/confirm", tags=["review"], dependencies=[secured])
    def review_mood_confirm(request: MoodReviewConfirmation) -> dict[str, Any]:
        """Confirm one or both bands for the current source-bound mood Review."""
        return _refusals_as_400(
            lambda: service.invoke("review.mood.confirm", _operation_arguments(request))
        )

    @app.post("/v1/library/tags/import/preview", tags=["library"], dependencies=[secured])
    def tag_import_preview(request: TagImportPreviewRequest) -> dict[str, Any]:
        """Preview tag changes from caller-supplied CSV bytes."""
        return _refusals_as_400(
            lambda: service.invoke(TAG_IMPORT_PREVIEW, _operation_arguments(request))
        )

    @app.post("/v1/library/lyrics/local/interrupted", tags=["library"], dependencies=[secured])
    def library_lyrics_local_interrupted() -> dict[str, Any]:
        """List interrupted exports that need a decision."""
        return _refusals_as_400(lambda: service.invoke("library.lyrics.local.interrupted", {}))

    @app.post("/v1/library/lyrics/local/keep", tags=["library"], dependencies=[secured])
    def library_lyrics_local_keep(request: KeepLyricsRequest) -> dict[str, Any]:
        """Keep the file and close the indicated journal entry."""
        return _refusals_as_400(
            lambda: service.invoke("library.lyrics.local.keep", _operation_arguments(request))
        )

    @app.post("/v1/library/lyrics/local/exports", tags=["library"], dependencies=[secured])
    def library_lyrics_local_exports(request: LocalLyricsTrack) -> dict[str, Any]:
        """Find the operation IDs for Undo of this song's exported lyrics."""
        return _refusals_as_400(
            lambda: service.invoke("library.lyrics.local.exports", _operation_arguments(request))
        )

    @app.post("/v1/library/lyrics/local/preview", tags=["library"], dependencies=[secured])
    def library_lyrics_local_preview(request: CopyLyricsRequest) -> dict[str, Any]:
        """Compare one song and its local lyrics file without a lookup."""
        return _refusals_as_400(
            lambda: service.invoke("library.lyrics.local.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/lyrics/local/execute", tags=["library"], dependencies=[secured])
    def library_lyrics_local_execute(request: ConfirmLyricsRequest) -> dict[str, Any]:
        """Copy the reviewed lyrics with the exact confirmation from the preview."""
        return _refusals_as_400(
            lambda: service.invoke("library.lyrics.local.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/lyrics/local/undo", tags=["library"], dependencies=[secured])
    def library_lyrics_local_undo(request: UndoLyricsRequest) -> dict[str, Any]:
        """Undo an unchanged lyrics export at its last confirmed location."""
        return _refusals_as_400(
            lambda: service.invoke("library.lyrics.local.undo", _operation_arguments(request))
        )

    @app.post("/v1/library/lyrics/batch/lookup", tags=["library"], dependencies=[secured])
    def lyrics_batch_lookup(request: LyricsBatchLookupRequest) -> dict[str, Any]:
        """Start a resumable lookup for missing lyrics in an album or the Library."""
        return _refusals_as_400(
            lambda: service.invoke(LYRICS_LOOKUP, _operation_arguments(request))
        )

    @app.post("/v1/library/musicbrainz-recheck/start", tags=["library"], dependencies=[secured])
    def musicbrainz_recheck_start(request: MusicBrainzRecheckStartRequest) -> dict[str, Any]:
        """Start Check matched tracks against MusicBrainz as a resumable run."""
        return _refusals_as_400(
            lambda: service.invoke(RECHECK_START, _operation_arguments(request))
        )

    @app.post("/v1/library/musicbrainz-recheck/status", tags=["library"], dependencies=[secured])
    def musicbrainz_recheck_status(request: MusicBrainzRecheckStatusRequest) -> dict[str, Any]:
        """Read the latest check of matched tracks against MusicBrainz and its tracks."""
        return _refusals_as_400(
            lambda: service.invoke(RECHECK_STATUS, _operation_arguments(request))
        )

    # 0.8.62 (plugins that propose, phase 5 part 2): plugin dispatch, an operation run.
    @app.post("/v1/library/plugins/run", tags=["library"], dependencies=[secured])
    def library_plugins_run(request: PluginRunStartRequest) -> dict[str, Any]:
        """Run a plugin's check, source or report over tracks as a resumable run."""
        return _refusals_as_400(lambda: service.invoke(PLUGIN_RUN, _operation_arguments(request)))

    @app.post("/v1/library/plugins/results", tags=["library"], dependencies=[secured])
    def library_plugins_results(request: PluginRunResultsRequest) -> dict[str, Any]:
        """Read a plugin run and a page of what it found."""
        return _refusals_as_400(
            lambda: service.invoke(PLUGIN_RESULTS, _operation_arguments(request))
        )

    @app.post("/v1/library/tags/inspect", tags=["library"], dependencies=[secured])
    def library_tags_inspect(request: TagInspectRequest) -> dict[str, Any]:
        """Read existing custom text tags and dedicated workflow tags for the selected tracks."""
        return _refusals_as_400(
            lambda: service.invoke(TAG_INSPECT, request.model_dump(mode="json"))
        )

    @app.post("/v1/library/tags/custom/index", tags=["library"], dependencies=[secured])
    def library_tags_custom_index() -> dict[str, Any]:
        """Start an operation run to index missing custom text tags for the Library."""
        return _refusals_as_400(lambda: service.invoke("library.tags.custom.index", {}))

    @app.post("/v1/library/tags/preview", tags=["library"], dependencies=[secured])
    def library_tags_preview(request: TagBatchRequest) -> dict[str, Any]:
        """Preview each selected track's exact declarative tag edits."""
        return _refusals_as_400(
            lambda: service.invoke(TAG_PREVIEW, request.model_dump(mode="json"))
        )

    @app.post("/v1/library/tags/apply", tags=["library"], dependencies=[secured])
    def library_tags_apply(request: TagApplyRequest) -> dict[str, Any]:
        """Apply one reviewed tag batch and return its Undo operation."""
        return _refusals_as_400(lambda: service.invoke(TAG_APPLY, _operation_arguments(request)))

    @app.post("/v1/library/tags/names/preview", tags=["library"], dependencies=[secured])
    def library_tags_names_preview(request: TagNamesPreviewRequest) -> dict[str, Any]:
        """Match a name pattern or prepare the exact tag preview."""
        return _refusals_as_400(
            lambda: service.invoke(TAG_NAMES_PREVIEW, request.model_dump(mode="json"))
        )

    @app.post("/v1/library/tags/track-list/preview", tags=["library"], dependencies=[secured])
    def library_tags_track_list_preview(request: TrackListPreviewRequest) -> dict[str, Any]:
        """Pair a pasted track list with one album's songs and preview the tags it proposes."""
        return _refusals_as_400(
            lambda: service.invoke("library.tags.track_list.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/tags/album-details/preview", tags=["library"], dependencies=[secured])
    def library_tags_album_details_preview(
        request: AlbumDetailsPreviewRequest,
    ) -> dict[str, Any]:
        """Preview copying album details and the cover from one song to other songs."""
        return _refusals_as_400(
            lambda: service.invoke(
                "library.tags.album_details.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/tags/album-details/execute", tags=["library"], dependencies=[secured])
    def library_tags_album_details_execute(
        request: AlbumDetailsExecuteRequest,
    ) -> dict[str, Any]:
        """Write one confirmed Copy album details preview and return both Undo operations."""
        return _refusals_as_400(
            lambda: service.invoke(
                "library.tags.album_details.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/tags/release/preview", tags=["library"], dependencies=[secured])
    def library_tags_release_preview(request: ReleasePreviewRequest) -> dict[str, Any]:
        """Preview missing disc titles, sort names, artist lists and recording credits.

        Separate artists need the approved credit and matching IDs already in the file.
        MP3 and MP2 lists use TXXX:ARTISTS in ID3v2.4. In ID3v2.3 Fill skips collaborations.
        Solo credits need no list and count as unchanged.
        Set conductor_only_manual to limit conductor, orchestra and soloist additions to
        personal approvals. Check conductor_counts, orchestra_counts, soloist_counts and each
        recording credit before confirming.
        """
        return _refusals_as_400(
            lambda: service.invoke(RELEASE_FILL_PREVIEW, request.model_dump(mode="json"))
        )

    @app.post("/v1/library/tags/batch/preview", tags=["library"], dependencies=[secured])
    def library_tags_batch_preview(request: TagBatchPreviewRequest) -> dict[str, Any]:
        """Start a resumable preview of one tag edit on any number of tracks."""
        return _refusals_as_400(
            lambda: service.invoke(TAG_BATCH_PREVIEW, request.model_dump(mode="json"))
        )

    @app.post("/v1/library/tags/batch/items", tags=["library"], dependencies=[secured])
    def library_tags_batch_items(request: TagBatchItemsRequest) -> dict[str, Any]:
        """Read one page of a large tag edit preview."""
        return _refusals_as_400(
            lambda: service.invoke(TAG_BATCH_ITEMS, request.model_dump(mode="json"))
        )

    @app.post("/v1/library/tags/batch/apply", tags=["library"], dependencies=[secured])
    def library_tags_batch_apply(request: TagBatchApplyRequest) -> dict[str, Any]:
        """Write one confirmed large tag edit as a resumable run."""
        return _refusals_as_400(
            lambda: service.invoke(TAG_BATCH_APPLY, _operation_arguments(request))
        )

    @app.post("/v1/library/tags/undo", tags=["library"], dependencies=[secured])
    def library_tags_undo(request: TagUndoRequest) -> dict[str, Any]:
        """Undo one tag edit, every chunk of a large edit included."""
        return _refusals_as_400(lambda: service.invoke(TAG_UNDO, _operation_arguments(request)))

    @app.post("/v1/library/lyrics/batch/preview", tags=["library"], dependencies=[secured])
    def lyrics_batch_preview(request: LyricsBatchTarget) -> dict[str, Any]:
        """Preview the exact new lyrics and optional synced files in one batch."""
        return _refusals_as_400(
            lambda: service.invoke("library.lyrics.batch.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/lyrics/batch/execute", tags=["library"], dependencies=[secured])
    def lyrics_batch_execute(request: LyricsBatchConfirmation) -> dict[str, Any]:
        """Write one explicitly confirmed lyrics batch and return its Undo operation."""
        return _refusals_as_400(
            lambda: service.invoke("library.lyrics.batch.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/tempo-key/batch/preview", tags=["library"], dependencies=[secured])
    def tempo_key_batch_preview(request: TempoKeyBatchPreviewRequest) -> dict[str, Any]:
        """Preview the selected exact BPM and key changes from a measurement run."""
        return _refusals_as_400(
            lambda: service.invoke("library.tempo_key.batch.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/tempo-key/batch/execute", tags=["library"], dependencies=[secured])
    def tempo_key_batch_execute(request: TempoKeyBatchExecuteRequest) -> dict[str, Any]:
        """Run the exact batch whose preview was confirmed."""
        return _refusals_as_400(
            lambda: service.invoke("library.tempo_key.batch.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/tempo-key/batch/writes", tags=["library"], dependencies=[secured])
    def tempo_key_batch_writes(request: TagBatchWritesQuery) -> dict[str, Any]:
        """List the last batches of BPM and key tags and what of them can still be undone."""
        return _refusals_as_400(
            lambda: service.invoke("library.tempo_key.batch.writes", _operation_arguments(request))
        )

    @app.post("/v1/library/tempo-key/batch/undo", tags=["library"], dependencies=[secured])
    def tempo_key_batch_undo(request: TagBatchUndoRequest) -> dict[str, Any]:
        """Undo the BPM and key tags one run wrote, or some of its songs, newest first, as a
        run."""
        return _refusals_as_400(
            lambda: service.invoke("library.tempo_key.batch.undo", _operation_arguments(request))
        )

    # 0.8.37 (part RP): the full-decode verification audit.
    @app.post("/v1/library/decode-verify/check", tags=["library"], dependencies=[secured])
    def decode_verify_check(request: DecodeVerifyCheckRequest) -> dict[str, Any]:
        """Verify selected Library files now by a full decode and store the results (files are only
        read)."""

        return _refusals_as_400(
            lambda: service.invoke("library.decode_verify.check", _operation_arguments(request))
        )

    @app.post("/v1/library/sound/plan", tags=["library"], dependencies=[secured])
    def library_sound_plan(request: SoundPlanRequest) -> dict[str, Any]:
        """Count the songs for a chain of sound steps and estimate its time and room."""
        return _refusals_as_400(
            lambda: service.invoke("library.sound.plan", _operation_arguments(request))
        )

    @app.post("/v1/library/sound/check", tags=["library"], dependencies=[secured])
    def library_sound_check(request: SoundCheckRequest) -> dict[str, Any]:
        """Start a run that reads the songs and plans the steps for each one."""
        return _refusals_as_400(
            lambda: service.invoke("library.sound.check", _operation_arguments(request))
        )

    @app.post("/v1/library/sound/rows", tags=["library"], dependencies=[secured])
    def library_sound_rows(request: SoundRowsRequest) -> dict[str, Any]:
        """List the songs of a sound check, also while it runs."""
        return _refusals_as_400(
            lambda: service.invoke("library.sound.rows", _operation_arguments(request))
        )

    @app.post("/v1/library/sound/preview", tags=["library"], dependencies=[secured])
    def library_sound_preview(request: SoundPreviewRequest) -> dict[str, Any]:
        """Keep the chosen songs of a sound check for one confirmed write."""
        return _refusals_as_400(
            lambda: service.invoke("library.sound.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/sound/execute", tags=["library"], dependencies=[secured])
    def library_sound_execute(request: FormatConversionExecuteRequest) -> dict[str, Any]:
        """Start an operation run that writes the confirmed songs."""
        return _refusals_as_400(
            lambda: service.invoke("library.sound.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/sound/undo", tags=["library"], dependencies=[secured])
    def library_sound_undo(request: SoundUndoRequest) -> dict[str, Any]:
        """Put a whole sound write back, or single songs of it."""
        return _refusals_as_400(
            lambda: service.invoke("library.sound.undo", _operation_arguments(request))
        )

    @app.post("/v1/library/sound/copies/update", tags=["library"], dependencies=[secured])
    def library_sound_copies_update(request: SoundCopiesRequest) -> dict[str, Any]:
        """Start the operation run that gives copies the tags their originals have now."""
        return _refusals_as_400(
            lambda: service.invoke("library.sound.copies.update", _operation_arguments(request))
        )

    @app.get("/v1/library/sound/recipes", tags=["library"], dependencies=[secured])
    def library_sound_recipes() -> dict[str, Any]:
        """List the saved recipes of the Sound workshop."""
        return _refusals_as_400(lambda: service.invoke("library.sound.recipes", {}))

    @app.post("/v1/library/sound/recipes/save", tags=["library"], dependencies=[secured])
    def library_sound_recipes_save(request: SoundRecipeSaveRequest) -> dict[str, Any]:
        """Save a recipe, or change the one with its ``id``."""
        return _refusals_as_400(
            lambda: service.invoke("library.sound.recipes.save", _operation_arguments(request))
        )

    @app.post("/v1/library/sound/recipes/delete", tags=["library"], dependencies=[secured])
    def library_sound_recipes_delete(request: SoundRecipeDeleteRequest) -> dict[str, Any]:
        """Delete a saved recipe. Files that were made with it stay as they are."""
        return _refusals_as_400(
            lambda: service.invoke("library.sound.recipes.delete", _operation_arguments(request))
        )

    @app.post("/v1/library/split-album/find", tags=["library"], dependencies=[secured])
    def library_split_album_find(request: SplitAlbumFindRequest) -> dict[str, Any]:
        """Start an operation run that looks for albums in one file with a cue sheet."""
        return _refusals_as_400(
            lambda: service.invoke("library.split_album.find", _operation_arguments(request))
        )

    @app.post("/v1/library/split-album/preview", tags=["library"], dependencies=[secured])
    def library_split_album_preview(request: SplitAlbumPreviewRequest) -> dict[str, Any]:
        """Show the songs of an album in one file, and keep them for one confirmed write.

        Show the last song's ``note`` if present. It does not block the split.
        """
        return _refusals_as_400(
            lambda: service.invoke("library.split_album.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/split-album/execute", tags=["library"], dependencies=[secured])
    def library_split_album_execute(request: SplitAlbumExecuteRequest) -> dict[str, Any]:
        """Start an operation run that writes the confirmed songs, all or none."""
        return _refusals_as_400(
            lambda: service.invoke("library.split_album.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/split-album/undo", tags=["library"], dependencies=[secured])
    def library_split_album_undo(request: SplitAlbumUndoRequest) -> dict[str, Any]:
        """Start an operation run that undoes the split of an album."""
        return _refusals_as_400(
            lambda: service.invoke("library.split_album.undo", _operation_arguments(request))
        )

    @app.post("/v1/library/convert-formats/plan", tags=["library"], dependencies=[secured])
    def library_convert_formats_plan(request: FormatConversionPlanRequest) -> dict[str, Any]:
        """Count the selected scope before previewing a conversion."""
        return _refusals_as_400(
            lambda: service.invoke("library.convert_formats.plan", _operation_arguments(request))
        )

    @app.post("/v1/library/convert-formats/preview", tags=["library"], dependencies=[secured])
    def library_convert_formats_preview(request: FormatConversionPlanRequest) -> dict[str, Any]:
        """Bind the exact format conversion preview."""
        return _refusals_as_400(
            lambda: service.invoke("library.convert_formats.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/convert-formats/execute", tags=["library"], dependencies=[secured])
    def library_convert_formats_execute(request: FormatConversionExecuteRequest) -> dict[str, Any]:
        """Start an operation run for the confirmed conversion."""
        return _refusals_as_400(
            lambda: service.invoke("library.convert_formats.execute", _operation_arguments(request))
        )

    @app.get("/v1/library/convert-formats/runs", tags=["library"], dependencies=[secured])
    def library_convert_formats_runs(limit: int = 50, offset: int = 0) -> dict[str, Any]:
        """List conversion operation runs."""
        return _refusals_as_400(
            lambda: service.invoke(
                "library.convert_formats.runs", {"limit": limit, "offset": offset}
            )
        )

    @app.post("/v1/library/convert-formats/undo", tags=["library"], dependencies=[secured])
    def library_convert_formats_undo(request: LosslessUndoRequest) -> dict[str, Any]:
        """Move the verified output to recovery and restore the original if replaced."""
        return _refusals_as_400(
            lambda: service.invoke("library.convert_formats.undo", _operation_arguments(request))
        )

    @app.post("/v1/library/leveling/plan", tags=["library"], dependencies=[secured])
    def library_leveling_plan(request: LevelingScopeRequest) -> dict[str, Any]:
        """Count the selected leveling scope."""
        return _refusals_as_400(
            lambda: service.invoke("library.leveling.plan", _operation_arguments(request))
        )

    @app.post("/v1/library/leveling/measure", tags=["library"], dependencies=[secured])
    def library_leveling_measure(request: LevelingScopeRequest) -> dict[str, Any]:
        """Start a resumable full-track loudness measurement."""
        return _refusals_as_400(
            lambda: service.invoke("library.leveling.measure", _operation_arguments(request))
        )

    @app.post("/v1/library/leveling/preview", tags=["library"], dependencies=[secured])
    def library_leveling_preview(request: LevelingPreviewRequest) -> dict[str, Any]:
        """Return the exact changes and one-use confirmation for a completed measurement."""
        return _refusals_as_400(
            lambda: service.invoke(
                "library.leveling.preview", request.model_dump(mode="json", exclude_none=True)
            )
        )

    @app.post("/v1/library/leveling/execute", tags=["library"], dependencies=[secured])
    def library_leveling_execute(request: LevelingExecuteRequest) -> dict[str, Any]:
        """Start an operation run for the confirmed leveling plan."""
        return _refusals_as_400(
            lambda: service.invoke("library.leveling.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/leveling/undo", tags=["library"], dependencies=[secured])
    def library_leveling_undo(request: LevelingUndoRequest) -> dict[str, Any]:
        """Restore the verified original for a completed leveling write."""
        return _refusals_as_400(
            lambda: service.invoke("library.leveling.undo", _operation_arguments(request))
        )

    @app.post("/v1/library/loudness-tags/audit", tags=["library"], dependencies=[secured])
    def library_loudness_tags_audit(request: LoudnessAuditRequest) -> dict[str, Any]:
        """List missing, inconsistent and stale ReplayGain tags."""
        return _refusals_as_400(
            lambda: service.invoke("library.loudness_tags.audit", _operation_arguments(request))
        )

    @app.post("/v1/library/loudness-tags/preview", tags=["library"], dependencies=[secured])
    def library_loudness_tags_preview(request: LoudnessPreviewRequest) -> dict[str, Any]:
        """Measure and preview exact ReplayGain tag changes."""
        return _refusals_as_400(
            lambda: service.invoke("library.loudness_tags.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/loudness-tags/execute", tags=["library"], dependencies=[secured])
    def library_loudness_tags_execute(request: LoudnessExecuteRequest) -> dict[str, Any]:
        """Write the exact ReplayGain tags confirmed by the matching preview."""
        return _refusals_as_400(
            lambda: service.invoke("library.loudness_tags.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/lossy-origin/audit", tags=["library"], dependencies=[secured])
    def library_lossy_origin_audit(request: LossyOriginAuditRequest) -> dict[str, Any]:
        """Measure the audio and cache its origin evidence."""
        return _refusals_as_400(
            lambda: service.invoke("library.lossy_origin.audit", _operation_arguments(request))
        )

    @app.get("/v1/library/lossy-origin/list", tags=["library"], dependencies=[secured])
    def library_lossy_origin_list(
        limit: int = 100, offset: int = 0, flagged_only: bool = False, csv_output: bool = False
    ) -> dict[str, Any]:
        """List current audio origin measurements."""
        return _refusals_as_400(
            lambda: service.invoke(
                "library.lossy_origin.list",
                {
                    "limit": limit,
                    "offset": offset,
                    "flagged_only": flagged_only,
                    "csv_output": csv_output,
                },
            )
        )

    @app.get("/v1/library/lossy-origin/spectrogram", tags=["library"], dependencies=[secured])
    def library_lossy_origin_spectrogram(path: str) -> dict[str, Any]:
        """Render a bounded PNG from an exact Library file."""
        return _refusals_as_400(
            lambda: service.invoke("library.lossy_origin.spectrogram", {"path": path})
        )

    @app.post("/v1/audio/trim/find", tags=["library"], dependencies=[secured])
    def audio_trim_find(request: AudioTrimFindRequest) -> dict[str, Any]:
        """Look for silence and other songs at the start and end of songs (files are only read)."""
        return _refusals_as_400(
            lambda: service.invoke("audio.trim.find", _operation_arguments(request))
        )

    @app.post("/v1/audio/trim/findings", tags=["library"], dependencies=[secured])
    def audio_trim_findings(request: AudioTrimFindingsRequest) -> dict[str, Any]:
        """List what was found, each with the request ``audio.trim.preview`` takes."""
        return _refusals_as_400(
            lambda: service.invoke("audio.trim.findings", _operation_arguments(request))
        )

    @app.post("/v1/audio/trim/dismiss", tags=["library"], dependencies=[secured])
    def audio_trim_dismiss(request: AudioTrimDismissRequest) -> dict[str, Any]:
        """Put findings aside, or bring them back."""
        return _refusals_as_400(
            lambda: service.invoke("audio.trim.dismiss", _operation_arguments(request))
        )

    @app.post("/v1/library/decode-verify/audit", tags=["library"], dependencies=[secured])
    def decode_verify_audit(request: DecodeVerifyAuditRequest) -> dict[str, Any]:
        """Verify the Library by a full decode (only files without a current result by default),
        in lane-admitted chunks; best as an operation run."""

        return _refusals_as_400(
            lambda: service.invoke("library.decode_verify.audit", _operation_arguments(request))
        )

    @app.post("/v1/library/decode-verify/findings", tags=["library"], dependencies=[secured])
    def decode_verify_findings(request: DecodeVerifyFindingsRequest) -> dict[str, Any]:
        """List what the full decode found (damaged and undecodable files by default) and the
        summary."""

        return _refusals_as_400(
            lambda: service.invoke("library.decode_verify.findings", _operation_arguments(request))
        )

    @app.post("/v1/library/changed-files/preview", tags=["library"], dependencies=[secured])
    def changed_files_preview(request: ChangedFilesPreviewRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("library.changed_files.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/changed-files/run", tags=["library"], dependencies=[secured])
    def changed_files_run(request: ChangedFilesRunRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("library.changed_files.run", _operation_arguments(request))
        )

    @app.post("/v1/library/changed-files/results", tags=["library"], dependencies=[secured])
    def changed_files_results(request: ChangedFilesResultsRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("library.changed_files.results", _operation_arguments(request))
        )

    @app.post("/v1/library/changed-files/undo/preview", tags=["library"], dependencies=[secured])
    def changed_files_undo_preview(request: ChangedFilesUndoPreviewRequest) -> dict[str, Any]:
        """The Undo of a decision to use present files from now on (reads the database only)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.changed_files.undo.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/changed-files/undo/execute", tags=["library"], dependencies=[secured])
    def changed_files_undo_execute(request: ChangedFilesUndoExecuteRequest) -> dict[str, Any]:
        """Bring the previewed files' earlier records back (never changes a media file)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.changed_files.undo.execute", _operation_arguments(request)
            )
        )

    # 0.8.63: the files an older version of the integrity audit checked.
    @app.post("/v1/library/integrity-recheck/run", tags=["library"], dependencies=[secured])
    def integrity_recheck_run(request: IntegrityRecheckRequest) -> dict[str, Any]:
        """Audit again the Library files whose saved integrity verdict is from an older audit
        version, or (``which``) those never checked or all of them, of one ``folder`` if given
        (writes the saved findings; reads media only); best as an operation run."""

        return _refusals_as_400(
            lambda: service.invoke("library.integrity_recheck.run", _operation_arguments(request))
        )

    # 0.8.14: the cover facts.
    @app.post("/v1/library/cover-facts/read", tags=["library"], dependencies=[secured])
    def cover_facts_read(request: CoverFactsReadRequest) -> dict[str, Any]:
        """Read the tag picture facts of the Library files without current ones (writes the
        cover facts; reads media only); best as an operation run (library/cover-facts/start)."""

        return _refusals_as_400(
            lambda: service.invoke("library.cover_facts.read", _operation_arguments(request))
        )

    @app.post("/v1/library/cover-facts/start", tags=["library"], dependencies=[secured])
    def cover_facts_start(request: CoverFactsStartRequest) -> dict[str, Any]:
        """Start the cover facts read as an operation run (a paused one is resumed)."""

        return _refusals_as_400(
            lambda: service.invoke("library.cover_facts.start", _operation_arguments(request))
        )

    @app.get("/v1/library/cover-facts/status", tags=["library"], dependencies=[secured])
    def cover_facts_status() -> dict[str, Any]:
        """Read-only: how many Library tracks have cover facts, and the read's runs."""

        return service.invoke("library.cover_facts.status", {})

    @app.post("/v1/library/cover-facts/cancel", tags=["library"], dependencies=[secured])
    def cover_facts_cancel() -> dict[str, Any]:
        """Cancel every active cover facts read (the facts already stored stay)."""

        return _refusals_as_400(lambda: service.invoke("library.cover_facts.cancel", {}))

    @app.post("/v1/library/cover-facts/summary", tags=["library"], dependencies=[secured])
    def cover_facts_summary(request: CoverFactsSummaryRequest) -> dict[str, Any]:
        """Read-only: each Library album's pictures compared (mixed covers, small covers)."""

        return _refusals_as_400(
            lambda: service.invoke("library.cover_facts.summary", _operation_arguments(request))
        )

    @app.post("/v1/library/identify", tags=["library"], dependencies=[secured])
    def identify(request: SelectedFilesRequest) -> dict[str, Any]:
        return service.identify(request.paths)

    @app.get("/v1/library/provider-retries", tags=["library"], dependencies=[secured])
    def provider_retries(
        limit: Annotated[int, Query(ge=1, le=10_000)] = 1000,
    ) -> dict[str, Any]:
        """Inspect durable provider retries, including their exponential next-attempt times."""

        return service.provider_retry_status(limit=limit)

    @app.post(
        "/v1/library/provider-retries/run-due",
        tags=["library"],
        dependencies=[secured],
    )
    def run_due_provider_retries(
        limit: Annotated[int, Query(ge=1, le=256)] = 256,
        request: ProviderRetryRunRequest | None = None,
    ) -> dict[str, Any]:
        """Priority-drain due retries only after each shared provider circuit recovers.

        An optional ``{"paths": [...]}`` body drains only those files' due retries.
        """

        return service.run_due_provider_retries(
            limit=limit, paths=list(request.paths) if request is not None else None
        )

    @app.post(
        "/v1/library/provider-retries/prune/preview",
        tags=["library"],
        dependencies=[secured],
    )
    def preview_provider_retry_prune() -> dict[str, Any]:
        """Preview retiring queued retries that no current source still needs; no changes."""

        return service.preview_provider_retry_prune()

    @app.post(
        "/v1/library/provider-retries/prune/execute",
        tags=["library"],
        dependencies=[secured],
    )
    def prune_provider_retries(request: ProviderRetryPruneRequest) -> dict[str, Any]:
        """Mark the exact previewed superseded retries superseded; history is kept."""

        return service.prune_provider_retries(confirmation_id=request.confirmation_id)

    @app.post("/v1/library/deep-research", tags=["library"], dependencies=[secured])
    def deep_research(request: DeepResearchRequest) -> dict[str, Any]:
        """Cross-check catalogs for the original album release date.

        Collection-only fallbacks remain unresolved, including incomplete Various Artists results.
        Each track has bounded elapsed and no-progress watchdogs. The rows left deferred are
        researched once more before the call returns (``completion``); ``complete_deferred``
        overrides ``deep_research_complete_deferred``.
        """

        return service.identify(
            request.paths, deep=True, complete_deferred=request.complete_deferred
        )

    @app.post("/v1/library/deep-research/deferred", tags=["library"], dependencies=[secured])
    def deep_research_deferred(request: DeepResearchDeferredRequest) -> dict[str, Any]:
        """Read-only: the rows whose saved Deep Research run is incomplete for a transient reason
        (provider unavailable, safety budget, network failure, a fingerprint to refresh) and the
        rows whose fingerprint went stale after research, each with its reason, run and finish time;
        next_step names library.deep_research."""

        return _refusals_as_400(
            lambda: service.invoke("library.deep_research.deferred", _operation_arguments(request))
        )

    @app.post(
        "/v1/library/artist-names/alphabet-lookup/run", tags=["library"], dependencies=[secured]
    )
    def artist_names_alphabet_lookup_run(request: AlphabetLookupRequest) -> dict[str, Any]:
        """0.9.8: count the artists whose name in your alphabet is not saved yet, or confirm the
        latest count once within an hour to look them up at MusicBrainz. No file changes."""
        return _refusals_as_400(
            lambda: service.invoke(
                "library.artist_names.alphabet_lookup.run", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/conductor-research/run", tags=["library"], dependencies=[secured])
    def conductor_research_run(request: ConductorResearchRequest) -> dict[str, Any]:
        """Count missing and retired recordings or confirm the latest count once within an hour."""
        return _refusals_as_400(
            lambda: service.invoke("library.conductor_research.run", _operation_arguments(request))
        )

    # 0.8.37 part AI: the AI research report and cover image reading (evidence only).
    @app.post("/v1/library/ai-research-report/run", tags=["library"], dependencies=[secured])
    def ai_research_report_run(request: AiEvidenceRunRequest) -> dict[str, Any]:
        """Ask the chosen provider for a research
        report on each hard track (or named track); evidence only, within the budgets. Best
        submitted as an operation run (``operations.runs.submit``)."""

        return _refusals_as_400(
            lambda: service.invoke("library.ai_research_report.run", _operation_arguments(request))
        )

    @app.post("/v1/library/ai-research-report/list", tags=["library"], dependencies=[secured])
    def ai_research_report_list(request: PathsRequest) -> dict[str, Any]:
        """Read-only: the named tracks' stored AI research reports, with the text that was
        sent."""

        return _refusals_as_400(
            lambda: service.invoke("library.ai_research_report.list", _operation_arguments(request))
        )

    @app.post("/v1/library/cover-reading/run", tags=["library"], dependencies=[secured])
    def cover_reading_run(request: AiEvidenceRunRequest) -> dict[str, Any]:
        """Ask the chosen vision model what each hard track's (or named
        track's) embedded cover says; evidence only, within the budgets. Best submitted as an
        operation run (``operations.runs.submit``)."""

        return _refusals_as_400(
            lambda: service.invoke("library.cover_reading.run", _operation_arguments(request))
        )

    @app.post("/v1/library/cover-reading/list", tags=["library"], dependencies=[secured])
    def cover_reading_list(request: PathsRequest) -> dict[str, Any]:
        """Read-only: the stored readings of the named tracks' embedded covers."""

        return _refusals_as_400(
            lambda: service.invoke("library.cover_reading.list", _operation_arguments(request))
        )

    @app.get("/v1/library/ai-evidence/spend", tags=["library"], dependencies=[secured])
    def ai_evidence_spend() -> dict[str, Any]:
        """Read-only: this month's AI evidence requests, tokens and cost per feature, against
        the caps."""

        return service.invoke("library.ai_evidence.spend", {})

    @app.post("/v1/library/integrity-audit", tags=["library"], dependencies=[secured])
    def integrity_audit(request: SelectedFilesRequest) -> dict[str, Any]:
        """Run separate bounded integrity checks; scanning alone does not prove integrity."""

        return service.integrity_audit(request.paths)

    # 0.8.x (unreleased; part Y): files BeatNeat cannot read.
    @app.post("/v1/library/unreadable/list", tags=["library"], dependencies=[secured])
    def unreadable_list(request: UnreadableListRequest) -> dict[str, Any]:
        """Read-only: the files whose audio cannot be read (each kind: drm_protected,
        audio_all_zero, not_audio, mostly_undecodable, damaged_frames), their readable copies,
        whether the name agrees with the tags and, with check_backups, the backup check."""

        return _refusals_as_400(
            lambda: service.invoke("library.unreadable.list", _operation_arguments(request))
        )

    @app.post("/v1/library/unreadable/recycle/preview", tags=["library"], dependencies=[secured])
    def unreadable_recycle_preview(request: UnreadableRecyclePreviewRequest) -> dict[str, Any]:
        """Read-only: which unreadable files can be removed (a confirmed readable copy, no backup
        that decodes better), with Plex user-data carry and exact companion files to recover
        bound into the confirmation_id."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.unreadable.recycle.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/unreadable/recycle/execute", tags=["library"], dependencies=[secured])
    def unreadable_recycle_execute(request: UnreadableRecycleExecuteRequest) -> dict[str, Any]:
        """Remove the previewed files recoverably after carrying their Plex user data and
        playlist entries to their readable copies. The result lists companion_completed and
        companion_failed. The run id restores audio and verified companion backups."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.unreadable.recycle.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/content-mismatch/audit", tags=["library"], dependencies=[secured])
    def content_mismatch_audit(request: ContentMismatchAuditRequest) -> dict[str, Any]:
        """List the Library files whose bytes are another format than their extension names
        (read-only): MP4/AAC under .mp3 and the like, with the extension each needs, and (while
        matroska_rename_to_mka is on) audio-only .webm and .mkv files with their .mka name. Best
        submitted as an operation run, which stops between files."""

        return _refusals_as_400(
            lambda: service.invoke("library.content_mismatch.audit", _operation_arguments(request))
        )

    # 0.8.x (unreleased; part C): rename another format under a file's name.
    @app.post(
        "/v1/library/content-mismatch/rename/preview", tags=["library"], dependencies=[secured]
    )
    def content_mismatch_rename_preview(
        request: ContentMismatchRenamePreviewRequest,
    ) -> dict[str, Any]:
        """Read-only: each file's content, its new name (.m4a for MP4/AAC; .mka for an audio-only
        .webm or .mkv) and whether it can be renamed now (never over an existing file; MP2 audio
        goes to the MP2 converter)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.content_mismatch.rename.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/library/content-mismatch/rename/execute", tags=["library"], dependencies=[secured]
    )
    def content_mismatch_rename_execute(
        request: ContentMismatchRenameExecuteRequest,
    ) -> dict[str, Any]:
        """Rename each ready file of the preview to its content's extension (journaled, undoable;
        Plex playlists and user data carried; rescanned)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.content_mismatch.rename.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/content-mismatch/rename/undo", tags=["library"], dependencies=[secured])
    def content_mismatch_rename_undo(request: ContentMismatchRenameUndoRequest) -> dict[str, Any]:
        """Put the files of one content-mismatch rename back to their former names."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.content_mismatch.rename.undo", _operation_arguments(request)
            )
        )

    # 0.7.97 part B (ruling dj): MPEG Layer II audio under an .mp3 name.
    @app.post("/v1/library/mp2-in-mp3/preview", tags=["library"], dependencies=[secured])
    def mp2_in_mp3_preview(request: Mp2InMp3PreviewRequest) -> dict[str, Any]:
        """Read-only: whether each file is Layer II under .mp3 and what the setting does."""

        return _refusals_as_400(
            lambda: service.invoke("library.mp2_in_mp3.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/mp2-in-mp3/execute", tags=["library"], dependencies=[secured])
    def mp2_in_mp3_execute(request: Mp2InMp3ExecuteRequest) -> dict[str, Any]:
        """Convert to a real MP3 (or rename to .mp2) each ready file of the preview."""

        return _refusals_as_400(
            lambda: service.invoke("library.mp2_in_mp3.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/mp2-in-mp3/undo", tags=["library"], dependencies=[secured])
    def mp2_in_mp3_undo(request: Mp2InMp3UndoRequest) -> dict[str, Any]:
        """Restore converted files' original MP2 bytes and renamed files' .mp3 names."""

        return _refusals_as_400(
            lambda: service.invoke("library.mp2_in_mp3.undo", _operation_arguments(request))
        )

    @app.post("/v1/library/mp2-in-mp3/journal", tags=["library"], dependencies=[secured])
    def mp2_in_mp3_journal(request: Mp2InMp3JournalRequest) -> dict[str, Any]:
        """Read-only: the MP2 conversion journal."""

        return _refusals_as_400(
            lambda: service.invoke("library.mp2_in_mp3.journal", _operation_arguments(request))
        )

    # 0.8.1: MPEG audio in a RIFF/WAVE container under an .mp3 name.
    @app.post("/v1/library/riff-wrapped-mp3/candidates", tags=["library"], dependencies=[secured])
    def riff_wrapped_mp3_candidates(request: RiffWrappedMp3CandidatesRequest) -> dict[str, Any]:
        """Read-only: the damaged sources that are RIFF-wrapped MP3s, with the repair's offer."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.riff_wrapped_mp3.candidates", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/riff-wrapped-mp3/preview", tags=["library"], dependencies=[secured])
    def riff_wrapped_mp3_preview(request: RiffWrappedMp3PreviewRequest) -> dict[str, Any]:
        """Read-only: the lossless remux planned for each RIFF-wrapped MP3."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.riff_wrapped_mp3.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/riff-wrapped-mp3/execute", tags=["library"], dependencies=[secured])
    def riff_wrapped_mp3_execute(request: RiffWrappedMp3ExecuteRequest) -> dict[str, Any]:
        """Remux each ready file of the preview into a plain MP3 (the original to recovery)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.riff_wrapped_mp3.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/riff-wrapped-mp3/undo", tags=["library"], dependencies=[secured])
    def riff_wrapped_mp3_undo(request: RiffWrappedMp3UndoRequest) -> dict[str, Any]:
        """Restore remuxed files' original bytes from recovery."""

        return _refusals_as_400(
            lambda: service.invoke("library.riff_wrapped_mp3.undo", _operation_arguments(request))
        )

    @app.post("/v1/library/riff-wrapped-mp3/journal", tags=["library"], dependencies=[secured])
    def riff_wrapped_mp3_journal(request: RiffWrappedMp3JournalRequest) -> dict[str, Any]:
        """Read-only: the RIFF-wrapped MP3 repair journal."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.riff_wrapped_mp3.journal", _operation_arguments(request)
            )
        )

    # 0.8.1: album posters Plex no longer has.
    @app.post("/v1/plex/posters/audit", tags=["plex"], dependencies=[secured])
    def plex_posters_audit(request: PlexPostersAuditRequest) -> dict[str, Any]:
        """Read-only: each album poster fetched (ok, missing, none, unreadable) and classified."""

        return _refusals_as_400(
            lambda: service.invoke("plex.posters.audit", _operation_arguments(request))
        )

    @app.post("/v1/plex/posters/misidentified/audit", tags=["plex"], dependencies=[secured])
    def plex_posters_misidentified_audit(
        request: PlexPostersMisidentifiedAuditRequest,
    ) -> dict[str, Any]:
        """Read-only: missing-poster albums without an embedded cover that look misidentified."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.posters.misidentified.audit", _operation_arguments(request)
            )
        )

    @app.post("/v1/plex/posters/repair/preview", tags=["plex"], dependencies=[secured])
    def plex_posters_repair_preview(request: PlexPostersRepairPreviewRequest) -> dict[str, Any]:
        """Read-only: each album's majority embedded cover to upload, for a reviewer."""

        return _refusals_as_400(
            lambda: service.invoke("plex.posters.repair.preview", _operation_arguments(request))
        )

    @app.post("/v1/plex/posters/repair/execute", tags=["plex"], dependencies=[secured])
    def plex_posters_repair_execute(request: PlexPostersRepairExecuteRequest) -> dict[str, Any]:
        """Upload, fetch back and journal each album's cover of an unchanged preview."""

        return _refusals_as_400(
            lambda: service.invoke("plex.posters.repair.execute", _operation_arguments(request))
        )

    @app.post("/v1/plex/posters/repair/undo", tags=["plex"], dependencies=[secured])
    def plex_posters_repair_undo(request: PlexPostersRepairUndoRequest) -> dict[str, Any]:
        """Select the poster Plex had before again where Plex still lists it."""

        return _refusals_as_400(
            lambda: service.invoke("plex.posters.repair.undo", _operation_arguments(request))
        )

    @app.post("/v1/plex/posters/repair/journal", tags=["plex"], dependencies=[secured])
    def plex_posters_repair_journal(request: PlexPostersRepairJournalRequest) -> dict[str, Any]:
        """Read-only: the poster repair journal."""

        return _refusals_as_400(
            lambda: service.invoke("plex.posters.repair.journal", _operation_arguments(request))
        )

    @app.post("/v1/library/approved-contradictions/audit", tags=["library"], dependencies=[secured])
    def approved_contradictions_audit(
        request: ApprovedContradictionsAuditRequest,
    ) -> dict[str, Any]:
        """Read-only: approved library copies whose album, edition or album-artist spelling
        contradicts the copy of the same recording the album-choice rules choose, each with the
        proposed rewrite. Spellings follow the name authority and the release's title
        (spelling_basis); a Various Artists copy decides only as a proven original. Best submitted
        as an operation run."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.approved_contradictions.audit", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/approved-placeholders/audit", tags=["library"], dependencies=[secured])
    def approved_placeholders_audit(request: ApprovedPlaceholdersAuditRequest) -> dict[str, Any]:
        """Read-only: approved library copies carrying a placeholder album ([Standalone Recordings],
        empty), no album artist beside it, or the date 1970-01-01; matching treats them as missing.
        Best submitted as an operation run."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.approved_placeholders.audit", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/library/approved-contradictions/rewrite/preview",
        tags=["library"],
        dependencies=[secured],
    )
    def approved_contradictions_rewrite_preview(
        request: ApprovedContradictionsRewritePreviewRequest,
    ) -> dict[str, Any]:
        """Read-only: the rewrites of the named contradicting approved copies, bound to their files,
        with a confirmation_id."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.approved_contradictions.rewrite.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/library/approved-contradictions/rewrite/execute",
        tags=["library"],
        dependencies=[secured],
    )
    def approved_contradictions_rewrite_execute(
        request: ApprovedContradictionsRewriteRequest,
    ) -> dict[str, Any]:
        """Rewrite the confirmed contradicting approved copies through review.approve_values and
        review.apply; best as an operation run."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.approved_contradictions.rewrite.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/spelling-splits/audit", tags=["library"], dependencies=[secured])
    def spelling_splits_audit(request: SpellingSplitsAuditRequest) -> dict[str, Any]:
        """Read-only: written files whose album, album artist or artist differs from Plex's only by
        spelling (spelling, name_form) or by credit (credit_differs, reported only), from a live
        plex.check of the paths or the stored Plex view; each proposes the authoritative spelling
        (the release's title and the name authority first, a file already in it kept). Best
        submitted as an operation run."""

        return _refusals_as_400(
            lambda: service.invoke("library.spelling_splits.audit", _operation_arguments(request))
        )

    @app.post(
        "/v1/library/spelling-splits/rewrite/preview", tags=["library"], dependencies=[secured]
    )
    def spelling_splits_rewrite_preview(
        request: SpellingSplitsRewritePreviewRequest,
    ) -> dict[str, Any]:
        """Read-only: the authoritative spellings of the named files bound to their current files,
        with a confirmation_id."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.spelling_splits.rewrite.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/library/spelling-splits/rewrite/execute", tags=["library"], dependencies=[secured]
    )
    def spelling_splits_rewrite_execute(request: SpellingSplitsRewriteRequest) -> dict[str, Any]:
        """Write the confirmed spellings through review.approve_values and review.apply (file name
        and folder kept); best as an operation run."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.spelling_splits.rewrite.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/audio/repair-truncated-frames/preview", tags=["library"], dependencies=[secured])
    def repair_truncated_frames_preview(request: AudioRepairPreviewRequest) -> dict[str, Any]:
        """List sources ending in a truncated final MPEG frame; binds a preview_id."""

        return service.preview_truncated_frame_repair(request.paths)

    @app.post("/v1/audio/repair-truncated-frames/execute", tags=["library"], dependencies=[secured])
    def repair_truncated_frames_execute(request: TruncatedFrameRepairRequest) -> dict[str, Any]:
        """Trim the previewed truncated final frames; Undo follows the Safety backup setting."""

        return service.execute_truncated_frame_repair(request.paths, request.preview_id)

    @app.post("/v1/audio/repair/undo", tags=["library"], dependencies=[secured])
    def audio_repair_undo(request: AudioRepairUndoRequest) -> dict[str, Any]:
        """Restore one repaired file from its kept full-file backup."""

        return service.undo_truncated_frame_repair(request.operation_id)

    # 0.8.x (part D): lossless audio repairs.
    @app.post("/v1/audio/repair-duration-header/preview", tags=["library"], dependencies=[secured])
    def audio_duration_header_preview(request: DurationHeaderPreviewRequest) -> dict[str, Any]:
        """Preview MP3 headers, checksums, unplayed first frames and gaps between frames."""

        return _refusals_as_400(
            lambda: service.invoke(
                "audio.repair_duration_header.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/audio/repair-duration-header/execute", tags=["library"], dependencies=[secured])
    def audio_duration_header_execute(request: DurationHeaderExecuteRequest) -> dict[str, Any]:
        """Apply the previewed MP3 repairs with identical decoded audio and an undoable original."""

        return _refusals_as_400(
            lambda: service.invoke(
                "audio.repair_duration_header.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/audio/rebuild-flac/preview", tags=["library"], dependencies=[secured])
    def audio_rebuild_flac_preview(request: FlacRebuildPreviewRequest) -> dict[str, Any]:
        """Read-only: which FLACs fail their checks, with the samples the decoder drops."""

        return _refusals_as_400(
            lambda: service.invoke("audio.rebuild_flac.preview", _operation_arguments(request))
        )

    @app.post("/v1/audio/rebuild-flac/execute", tags=["library"], dependencies=[secured])
    def audio_rebuild_flac_execute(request: FlacRebuildExecuteRequest) -> dict[str, Any]:
        """Rebuild the previewed FLACs (same audio and tags; the original to recovery)."""

        return _refusals_as_400(
            lambda: service.invoke("audio.rebuild_flac.execute", _operation_arguments(request))
        )

    @app.post("/v1/audio/replace-from-backup/preview", tags=["library"], dependencies=[secured])
    def audio_replace_from_backup_preview(request: AudioRepairPreviewRequest) -> dict[str, Any]:
        """Read-only: each file's copies in the mirror folders, compared by decoding."""

        return _refusals_as_400(
            lambda: service.invoke(
                "audio.replace_from_backup.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/audio/replace-from-backup/execute", tags=["library"], dependencies=[secured])
    def audio_replace_from_backup_execute(request: AudioRepairExecuteRequest) -> dict[str, Any]:
        """Give the previewed files their copy's audio under their own tags."""

        return _refusals_as_400(
            lambda: service.invoke(
                "audio.replace_from_backup.execute", _operation_arguments(request)
            )
        )

    # 0.8.63: an MP4 whose media-data size counts more than the file holds.
    @app.post("/v1/audio/repair-mp4-container/preview", tags=["library"], dependencies=[secured])
    def audio_repair_mp4_container_preview(request: AudioRepairPreviewRequest) -> dict[str, Any]:
        """Read-only: which MP4 files declare more media data than they hold, every sample in."""

        return _refusals_as_400(
            lambda: service.invoke(
                "audio.repair_mp4_container.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/audio/repair-mp4-container/execute", tags=["library"], dependencies=[secured])
    def audio_repair_mp4_container_execute(request: AudioRepairExecuteRequest) -> dict[str, Any]:
        """Correct the previewed files' media-data size (only that field; the original to
        recovery)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "audio.repair_mp4_container.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/audio/repair-files/preview", tags=["library"], dependencies=[secured])
    def audio_repair_files_preview(request: RepairFilesPreviewRequest) -> dict[str, Any]:
        """Read-only: every audio repair the songs need, in the order they would run."""

        return _refusals_as_400(
            lambda: service.invoke("audio.repair_files.preview", _operation_arguments(request))
        )

    @app.post("/v1/audio/repair-files/execute", tags=["library"], dependencies=[secured])
    def audio_repair_files_execute(request: RepairFilesExecuteRequest) -> dict[str, Any]:
        """Repair the previewed songs; each repair keeps its own backup and receipt."""

        return _refusals_as_400(
            lambda: service.invoke("audio.repair_files.execute", _operation_arguments(request))
        )

    @app.post("/v1/audio/repair-files/undo", tags=["library"], dependencies=[secured])
    def audio_repair_files_undo(request: RepairFilesUndoRequest) -> dict[str, Any]:
        """Undo the named repairs, newest first, each from its own receipt."""

        return _refusals_as_400(
            lambda: service.invoke("audio.repair_files.undo", _operation_arguments(request))
        )

    # 0.9.1: silence or another song's audio cut off a song's start or end.
    @app.post("/v1/audio/trim/preview", tags=["library"], dependencies=[secured])
    def audio_trim_preview(request: AudioTrimPreviewRequest) -> dict[str, Any]:
        """Read-only: what each cut removes, the new length, the tags it drops, or why not."""

        return _refusals_as_400(
            lambda: service.invoke("audio.trim.preview", _operation_arguments(request))
        )

    @app.post("/v1/audio/trim/execute", tags=["library"], dependencies=[secured])
    def audio_trim_execute(request: AudioTrimExecuteRequest) -> dict[str, Any]:
        """Trim the previewed songs, each proven by decoding; the originals go to recovery."""

        return _refusals_as_400(
            lambda: service.invoke("audio.trim.execute", _operation_arguments(request))
        )

    @app.post("/v1/audio/trim/undo", tags=["library"], dependencies=[secured])
    def audio_trim_undo(request: AudioTrimUndoRequest) -> dict[str, Any]:
        """Restore trimmed songs' original bytes from recovery."""

        return _refusals_as_400(
            lambda: service.invoke("audio.trim.undo", _operation_arguments(request))
        )

    @app.post("/v1/audio/lossless-repairs/undo", tags=["library"], dependencies=[secured])
    def audio_lossless_repairs_undo(request: AudioRepairJournalUndoRequest) -> dict[str, Any]:
        """Restore repaired files' original bytes from recovery."""

        return _refusals_as_400(
            lambda: service.invoke("audio.lossless_repairs.undo", _operation_arguments(request))
        )

    @app.post("/v1/audio/lossless-repairs/journal", tags=["library"], dependencies=[secured])
    def audio_lossless_repairs_journal(request: AudioRepairJournalRequest) -> dict[str, Any]:
        """Read-only: the lossless audio repair journal."""

        return _refusals_as_400(
            lambda: service.invoke("audio.lossless_repairs.journal", _operation_arguments(request))
        )

    @app.post("/v1/library/source-recovery/review", tags=["library"], dependencies=[secured])
    def source_recovery_review(request: SourceRecoveryReviewRequest) -> dict[str, Any]:
        """Classify exact source health and verified-backup evidence without restoring bytes."""

        return service.source_recovery_review(request.paths)

    @app.post("/v1/library/written-twins/lookup", tags=["library"], dependencies=[secured])
    def written_twins_lookup(request: PathsRequest) -> dict[str, Any]:
        """Name each file's byte-identical written twin and the values written to it.

        Read-only: research follows this twin (one ``written-twin`` proposal); a file is hashed only
        when a committed write started from a file of exactly its size.
        """

        return service.lookup_written_twins(request.paths)

    @app.post("/v1/library/process", tags=["library"], dependencies=[secured])
    def process_library(request: LibraryProcessRequest) -> dict[str, Any]:
        """Prepare exact paths through three bounded rolling read/research lanes.

        A queued path starts as soon as one lane frees; provider quotas remain process-wide and
        durable evidence keeps retries resumable. A shared provider cooldown is waited out
        within ``provider_recovery_seconds`` unless ``wait_for_provider_recovery`` is false.
        """

        return service.process_library(
            request.paths,
            **_provider_recovery_arguments(
                {
                    "wait_for_provider_recovery": request.wait_for_provider_recovery,
                    "provider_recovery_seconds": request.provider_recovery_seconds,
                }
            ),
        )

    @app.post("/v1/library/full-auto/plan", tags=["library"], dependencies=[secured])
    def plan_full_auto(request: FullAutoPlanRequest) -> dict[str, Any]:
        """Dry-run plan of Full Auto: each track's tier, route, outcome, hold reason, fields written
        and kept, candidate, release and cover, decided by Full Auto's own code in a database
        rehearsal that is rolled back; nothing is written."""

        return _refusals_as_400(
            lambda: service.plan_full_auto(
                request.paths,
                naming_template=request.naming_template,
                path_update_mode=request.path_update_mode,
                artwork_choices=request.artwork_choices,
            )
        )

    @app.post("/v1/library/tranche/preview", tags=["library"], dependencies=[secured])
    def preview_tranche(request: TranchePreviewRequest) -> dict[str, Any]:
        """Validate a reviewed tranche's decisions document; no write."""

        return _refusals_as_400(lambda: service.preview_tranche(request.items, name=request.name))

    @app.post("/v1/library/tranche/execute", tags=["library"], dependencies=[secured])
    def execute_tranche(request: TrancheExecuteRequest) -> dict[str, Any]:
        """Run (or resume) a tranche job end to end. Long: submit it as an operation run (POST
        /v1/operations/runs/submit) to keep the client free."""

        return _refusals_as_400(
            lambda: service.execute_tranche(
                request.items,
                confirmation_id=request.confirmation_id,
                tranche_id=request.tranche_id,
                name=request.name,
                continue_after_gate=request.continue_after_gate,
                stop_after_pilot=request.stop_after_pilot,
            )
        )

    @app.post("/v1/library/tranche/get", tags=["library"], dependencies=[secured])
    def get_tranche(request: TrancheGetRequest) -> dict[str, Any]:
        """One tranche job: steps, items, receipt (read-only)."""

        return _refusals_as_400(
            lambda: service.get_tranche(
                request.tranche_id,
                items_offset=request.items_offset,
                items_limit=request.items_limit,
                state=request.state,
            )
        )

    @app.post("/v1/library/tranche/list", tags=["library"], dependencies=[secured])
    def list_tranches(request: TrancheListRequest) -> dict[str, Any]:
        """Tranche jobs newest first (read-only)."""

        return _refusals_as_400(
            lambda: service.list_tranches(
                status=request.status, limit=request.limit, offset=request.offset
            )
        )

    # 0.7.96 part C (A4): the tool alone against a tranche's review.
    @app.post("/v1/library/tranche/accuracy", tags=["library"], dependencies=[secured])
    def tranche_accuracy(request: TrancheAccuracyRequest) -> dict[str, Any]:
        """A tranche's reviewed decisions against a Full Auto plan made before the review."""

        return _refusals_as_400(
            lambda: service.tranche_accuracy(
                request.tranche_id,
                plan=request.plan,
                plan_run_id=request.plan_run_id,
                limit=request.limit,
            )
        )

    # 0.7.96 part C (A5): the decided rows a changed ruling affects.
    @app.post("/v1/library/ruling-impact/preview", tags=["library"], dependencies=[secured])
    def ruling_impact_preview(request: RulingImpactPreviewRequest) -> dict[str, Any]:
        """The decided rows depending on a setting, question or deciding copy."""

        return _refusals_as_400(
            lambda: service.preview_ruling_impact(
                setting=request.setting,
                value=request.value,
                value_given="value" in request.model_fields_set,
                question=request.question,
                decided_by=None if request.decided_by is None else Path(request.decided_by),
                limit=request.limit,
            )
        )

    @app.post("/v1/library/full-auto/preview", tags=["library"], dependencies=[secured])
    def preview_full_auto(request: FullAutoPreviewRequest) -> dict[str, Any]:
        """Preview the exact enabled Full Auto batch without changing files.

        preview.companion_moves binds exact source and destination paths for companion files.
        preview.cue_sheet_holds lists paths kept under full_auto_cue_sheets (default review).
        A reviewed cover with image_url and sha256 may carry the viewed image's perceptual_hash;
        with full_auto_reviewed_cover_store the preview fetches and checks those covers now and
        keeps the accepted bytes (reviewed_cover_store).
        """

        return service.preview_full_auto(
            request.paths,
            naming_template=request.naming_template,
            path_update_mode=request.path_update_mode,
            **_artwork_choices_kwargs(request),
        )

    @app.post("/v1/library/full-auto/execute", tags=["library"], dependencies=[secured])
    def execute_full_auto(request: FullAutoRequest) -> dict[str, Any]:
        """Execute an unchanged batch with explicit write, retry, review, and no-op outcomes.

        Review any companion_review paths and confirm a fresh preview for those songs.
        A cue_sheet_hold keeps the current path while allowing in-place tags.

        Items name a reviewed cover's evidence (artwork_choice_source, or artwork_choice_checks when
        nothing offers it) and a standardized name another file holds (filename_collision). A
        reviewed cover also replaces the cover of a kept album (artwork_choice_replaced_current);
        one that is not embedded is reported (artwork_choice_not_applied,
        artwork_choice_not_applied_reason and _message; it requires attention) and counted
        (artwork_choice_not_applied_count and _paths). A reviewed cover that is already the embedded
        front cover byte for byte is not written again (artwork_choice_already_embedded); an
        approved album change whose cover could not be fetched reports album_deferred,
        album_deferred_fields and proposed.not_written (the approved values not written), requires
        attention and is counted (album_change_deferred_count and _paths); a reviewed cover wins
        over a verified Apple collection's own cover. A held track's reviewed cover is embedded as a
        cover-only write (artwork_embedded_on_hold, artwork_embedded_on_hold_count; setting
        full_auto_reviewed_cover_on_held_tracks), its tags and hold unchanged; exclusions report
        artwork_choice_not_applied_reason track_held_excluded and artwork_on_hold_exclusion. A
        reviewed cover that cannot be obtained leaves the album and tags written and a cover-only
        retry pending (cover_retry_pending, cover_retry_pending_count; /v1/artwork/cover-retries);
        artwork_reviewed_cover_match and artwork_reviewed_cover_from_store say how a reviewed cover
        matched. A Various Artists original whose tags equal its candidate's release is
        verified_as_is; a chart/promo compilation album, its generic sleeve or an unproven
        single-as-album is held (compilation_album_automatic, compilation_sleeve_kept,
        single_as_album_unproven). With full_auto_store_graphic_cover hold, a track whose best cover
        is a store graphic is held whole before Full Auto's own approval, nothing written (outcome
        store_graphic_cover_held, proposed.not_written, store_graphic_cover_held_count and _paths);
        hold_cover writes the tags and holds the cover; an album change that keeps the previous
        album's cover because of the setting is flagged artwork_stale
        (full_auto_store_graphic_album_change).
        """

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="A Full Auto preview ID is required.")
        return service.execute_full_auto(
            request.paths,
            confirmation_id=request.confirmation_id,
            naming_template=request.naming_template,
            path_update_mode=request.path_update_mode,
            **_artwork_choices_kwargs(request),
        )

    @app.post(
        "/v1/library/full-auto/item-undo/preview",
        tags=["library"],
        dependencies=[secured],
    )
    def preview_full_auto_item_undo(request: FullAutoItemUndoPreviewRequest) -> dict[str, Any]:
        """Preview restoring the exact writes for one completed Full Auto queue item."""

        return service.preview_full_auto_item_undo(
            metadata_operation_id=request.metadata_operation_id,
            filename_operation_id=request.filename_operation_id,
            artwork_operation_ids=request.artwork_operation_ids,
        )

    @app.post(
        "/v1/library/full-auto/item-undo/execute",
        tags=["library"],
        dependencies=[secured],
    )
    def execute_full_auto_item_undo(request: FullAutoItemUndoRequest) -> dict[str, Any]:
        """Restore one exact Full Auto item while leaving the remaining queue untouched."""

        if request.confirmation_id is None:
            raise HTTPException(
                status_code=400, detail="A Full Auto item undo preview ID is required."
            )
        return service.execute_full_auto_item_undo(
            metadata_operation_id=request.metadata_operation_id,
            filename_operation_id=request.filename_operation_id,
            artwork_operation_ids=request.artwork_operation_ids,
            confirmation_id=request.confirmation_id,
        )

    @app.post("/v1/library/full-auto/album-undo/preview", tags=["library"], dependencies=[secured])
    def preview_full_auto_album_undo(request: FullAutoAlbumUndoPreviewRequest) -> dict[str, Any]:
        """Preview Undo for one exact completed Full Auto album move."""
        return service.preview_full_auto_album_undo(request.group_id)

    @app.post("/v1/library/full-auto/album-undo/execute", tags=["library"], dependencies=[secured])
    def execute_full_auto_album_undo(request: FullAutoAlbumUndoRequest) -> dict[str, Any]:
        """Restore the confirmed tracks and companions in reverse move order."""
        return service.execute_full_auto_album_undo(request.group_id, request.confirmation_id)

    @app.post("/v1/library/rename/batch/preview", tags=["library"], dependencies=[secured])
    def library_rename_batch_preview(request: RenameBatchPreviewRequest) -> dict[str, Any]:
        """Start a preview of the saved naming pattern across all Library folders."""
        return _refusals_as_400(
            lambda: service.invoke("library.rename.batch.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/rename/batch/items", tags=["library"], dependencies=[secured])
    def library_rename_batch_items(request: RenameBatchItemsRequest) -> dict[str, Any]:
        """Read one page of songs, playlists or warnings from a whole-library preview."""
        return _refusals_as_400(
            lambda: service.invoke("library.rename.batch.items", _operation_arguments(request))
        )

    @app.post("/v1/library/rename/batch/execute", tags=["library"], dependencies=[secured])
    def library_rename_batch_execute(request: RenameBatchExecuteRequest) -> dict[str, Any]:
        """Start one confirmed Rename with the matching copy choice, one album at a time."""
        return _refusals_as_400(
            lambda: service.invoke("library.rename.batch.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/rename/preview", tags=["library"], dependencies=[secured])
    def preview_filename_rename(request: FilenameRenamePreviewRequest) -> dict[str, Any]:
        """Preview renames and exact companion moves, skipping conflicting destinations.

        The preview normalizes legacy track positions.
        """

        return service.preview_filename_rename(
            request.paths,
            over_long_only=request.over_long_only,
            move_folder_rest=request.move_folder_rest,
        )

    @app.post("/v1/library/rename/execute", tags=["library"], dependencies=[secured])
    def execute_filename_rename(request: FilenameRenameRequest) -> dict[str, Any]:
        """Execute a confirmed rename and its listed companion moves or image copies."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="A filename preview ID is required.")
        return service.execute_filename_rename(
            request.paths,
            confirmation_id=request.confirmation_id,
            over_long_only=request.over_long_only,
            move_folder_rest=request.move_folder_rest,
            playlist_exception_confirmation_id=request.playlist_exception_confirmation_id,
            navidrome_unread=request.navidrome_unread or "leave",
        )

    @app.post(
        "/v1/library/rename/undo/{operation_id}/preview", tags=["library"], dependencies=[secured]
    )
    def preview_filename_undo(operation_id: str) -> dict[str, Any]:
        """Show the earlier names and lyrics that cannot follow."""
        return service.invoke("library.rename.undo.preview", {"operation_id": operation_id})

    @app.post("/v1/library/rename/undo/{operation_id}", tags=["library"], dependencies=[secured])
    def undo_filename_rename(operation_id: str) -> dict[str, Any]:
        """Restore original audio and companion paths from a committed rename."""

        return service.undo_filename_rename(operation_id)

    @app.post("/v1/library/delete/preview", tags=["library"], dependencies=[secured])
    def preview_library_delete(request: LibraryDeletePreviewRequest) -> dict[str, Any]:
        """Preview recoverable removal of exact inventory paths and their orphaned companions."""

        return service.preview_library_delete(
            request.paths, playlist_removal_choice=request.playlist_removal_choice
        )

    @app.post("/v1/library/delete/execute", tags=["library"], dependencies=[secured])
    def execute_library_delete(request: LibraryDeleteRequest) -> dict[str, Any]:
        """Move only previewed files and backed-up orphans to recoverable storage."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="A delete preview ID is required.")
        return service.execute_library_delete(
            request.paths,
            confirmation_id=request.confirmation_id,
            successor_paths=request.successor_paths,
            playlist_removal_choice=request.playlist_removal_choice,
            playlist_exception_confirmation_id=request.playlist_exception_confirmation_id,
        )

    @app.post("/v1/library/convert-lossless/candidates", tags=["library"], dependencies=[secured])
    def lossless_candidates(request: LosslessCandidatesRequest) -> dict[str, Any]:
        """List WAV/SHN files under folders (default: the saved scan roots); read-only."""

        return service.lossless_conversion_candidates(
            request.roots, limit=request.limit, recursive=request.recursive
        )

    @app.post("/v1/library/convert-lossless/preview", tags=["library"], dependencies=[secured])
    def lossless_preview(request: LosslessConversionPreviewRequest) -> dict[str, Any]:
        """Preview a verified WAV/SHN -> FLAC conversion; binds a confirmation_id."""

        return service.preview_lossless_conversion(request.paths)

    @app.post("/v1/library/convert-lossless/execute", tags=["library"], dependencies=[secured])
    def lossless_execute(request: LosslessConversionRequest) -> dict[str, Any]:
        """Convert the unchanged preview; originals go to recovery when replacing."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="A conversion confirmation_id is required.")
        return service.execute_lossless_conversion(
            request.paths,
            confirmation_id=request.confirmation_id,
            playlist_exception_confirmation_id=request.playlist_exception_confirmation_id,
        )

    @app.post("/v1/library/convert-lossless/undo", tags=["library"], dependencies=[secured])
    def lossless_undo(request: LosslessUndoRequest) -> dict[str, Any]:
        """Restore the original from recovery and move the FLAC to recovery."""

        return service.undo_lossless_conversion(request.operation_id)

    @app.get("/v1/library/convert-lossless/history", tags=["library"], dependencies=[secured])
    def lossless_history(limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> dict[str, Any]:
        """Recent conversions with their journaled state and Undo availability."""

        return service.lossless_conversion_history(limit=limit)

    @app.post("/v1/library/export", tags=["library"], dependencies=[secured])
    def export_library(request: ExportRequest) -> dict[str, Any]:
        return service.export_library(
            request.target,
            export_format=request.export_format,
            path_privacy=request.path_privacy,
            relative_root=request.relative_root,
            replace_existing=request.replace_existing,
        )

    @app.post("/v1/library/saved-views/list", tags=["library"], dependencies=[secured])
    def library_saved_views_list(request: ListSavedViewsRequest) -> dict[str, Any]:
        """List named views and available columns for a Library view."""
        return _refusals_as_400(
            lambda: service.invoke("library.saved_views.list", _operation_arguments(request))
        )

    @app.post("/v1/library/saved-views/save", tags=["library"], dependencies=[secured])
    def library_saved_views_save(request: SaveSavedViewRequest) -> dict[str, Any]:
        """Save view preferences, using the current revision when updating an existing view."""
        return _refusals_as_400(
            lambda: service.invoke("library.saved_views.save", _operation_arguments(request))
        )

    @app.post("/v1/library/saved-views/delete", tags=["library"], dependencies=[secured])
    def library_saved_views_delete(request: DeleteSavedViewRequest) -> dict[str, Any]:
        """Remove the named view at the given revision."""
        return _refusals_as_400(
            lambda: service.invoke("library.saved_views.delete", _operation_arguments(request))
        )

    @app.post("/v1/library/saved-views/read", tags=["library"], dependencies=[secured])
    def library_saved_views_read(request: ReadSavedViewRequest) -> dict[str, Any]:
        """Read current rows, including indexed custom columns when requested."""
        return _refusals_as_400(
            lambda: service.invoke("library.saved_views.read", _operation_arguments(request))
        )

    @app.post("/v1/library/saved-views/export", tags=["library"], dependencies=[secured])
    def library_saved_views_export(request: ExportSavedViewRequest) -> dict[str, Any]:
        """Write a new CSV report using the saved or draft layout's columns."""
        return _refusals_as_400(
            lambda: service.invoke("library.saved_views.export", _operation_arguments(request))
        )

    @app.get("/v1/review", tags=["review"], dependencies=[secured])
    def review_queue(
        limit: int = 100,
        offset: int = 0,
        damaged_only: bool = False,
        undecided_only: bool = False,
        include_why: bool = False,
    ) -> dict[str, Any]:
        """Review rows with each reviewer decision and ``recording_check_pending``.

        Use ``undecided_only`` to filter them and ``include_why`` for the structured why.
        """

        return service.list_review(
            limit=limit,
            offset=offset,
            damaged_only=damaged_only,
            undecided_only=undecided_only,
            include_why=include_why,
        )

    @app.post("/v1/review/unapprove", tags=["review"], dependencies=[secured])
    def review_unapprove(request: ReviewUnapproveRequest) -> dict[str, Any]:
        """Withdraw an approval that has not been applied; the proposal waits again. No media."""

        return _refusals_as_400(
            lambda: service.unapprove(
                request.path, approval_id=request.approval_id, precondition=request.precondition
            )
        )

    @app.post("/v1/review/keep", tags=["review"], dependencies=[secured])
    def review_keep(request: ReviewKeepRequest) -> dict[str, Any]:
        """Accept the track's current tags as reviewed: a durable keep; no media."""

        return _refusals_as_400(lambda: service.keep_reviewed(request.path, note=request.note))

    @app.post("/v1/review/decisions/record", tags=["review"], dependencies=[secured])
    def review_decisions_record(request: ReviewerDecisionRecordRequest) -> dict[str, Any]:
        """Record a durable reviewer decision without writing media.

        A pending recording check requires a listener before a candidate or values decision.
        The result and its approval include recording_accepted and a message in that case.
        """

        return _refusals_as_400(
            lambda: service.record_reviewer_decision(
                request.path,
                kind=request.kind,
                note=request.note,
                release_id=request.release_id,
                recording_id=request.recording_id,
                values=request.values,
                locks=request.locks,
                cover=request.cover,
            )
        )

    @app.post("/v1/review/decisions/batch/preview", tags=["review"], dependencies=[secured])
    def review_decisions_batch_preview(request: StandingBatchPreview) -> dict[str, Any]:
        return _refusals_as_400(lambda: service.preview_standing_decision_batch(request))

    @app.post("/v1/review/decisions/batch/record", tags=["review"], dependencies=[secured])
    def review_decisions_batch_record(request: StandingBatchRecord) -> dict[str, Any]:
        return _refusals_as_400(lambda: service.record_standing_decision_batch(request))

    @app.post("/v1/review/decisions/list", tags=["review"], dependencies=[secured])
    def review_decisions_list(request: ReviewerDecisionListRequest) -> dict[str, Any]:
        """List reviewer decisions with whether each still fits (read-only)."""

        return _refusals_as_400(
            lambda: service.list_reviewer_decisions(
                paths=request.paths,
                kinds=request.kinds,
                statuses=request.statuses,
                limit=request.limit,
                offset=request.offset,
            )
        )

    @app.post("/v1/review/decisions/revoke", tags=["review"], dependencies=[secured])
    def review_decisions_revoke(request: ReviewerDecisionRevokeRequest) -> dict[str, Any]:
        """Withdraw an active or stale reviewer decision; never writes media."""

        return _refusals_as_400(
            lambda: service.revoke_reviewer_decision(request.decision_id, reason=request.reason)
        )

    @app.post("/v1/review/decisions/reconcile", tags=["review"], dependencies=[secured])
    def review_decisions_reconcile(request: ReviewerDecisionReconcileRequest) -> dict[str, Any]:
        """Record stale decisions and approve fitting ones; never writes media."""

        return _refusals_as_400(
            lambda: service.reconcile_reviewer_decisions(paths=request.paths, limit=request.limit)
        )

    @app.get("/v1/review/damaged-sources", tags=["review"], dependencies=[secured])
    def review_damaged_sources(
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        """List damaged sources retained for manual review (never written automatically)."""

        return service.list_damaged_sources(limit=limit, offset=offset)

    @app.get("/v1/review/candidates", tags=["review"], dependencies=[secured])
    def review_candidates(path: Path, limit: int = 100) -> dict[str, Any]:
        return service.list_candidates(path, limit=limit)

    @app.get("/v1/review/dossier/{candidate_id}", tags=["review"], dependencies=[secured])
    def review_dossier(candidate_id: str) -> dict[str, Any]:
        return service.get_dossier(candidate_id)

    # 0.8.x (unreleased; part C): approvals that wrote other values than their candidate.
    @app.post("/v1/review/approval-divergence/audit", tags=["review"], dependencies=[secured])
    def approval_divergence_audit(request: ApprovalDivergenceAuditRequest) -> dict[str, Any]:
        """Read-only: current files whose newest approval wrote other values than its candidate,
        classified (genuine, legitimate, punctuation_only, unclear; owner_values counted)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "review.approval_divergence.audit", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/review/approval-divergence/reopen/preview", tags=["review"], dependencies=[secured]
    )
    def approval_divergence_reopen_preview(
        request: ApprovalDivergenceReopenPreviewRequest,
    ) -> dict[str, Any]:
        """Read-only: the genuine files that would go back to Review as proposals."""

        return _refusals_as_400(
            lambda: service.invoke(
                "review.approval_divergence.reopen.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/review/approval-divergence/reopen/execute", tags=["review"], dependencies=[secured]
    )
    def approval_divergence_reopen_execute(
        request: ApprovalDivergenceReopenExecuteRequest,
    ) -> dict[str, Any]:
        """Send the preview's files back to Review (database only; nothing is written)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "review.approval_divergence.reopen.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/review/approval-divergence/reopen/undo", tags=["review"], dependencies=[secured])
    def approval_divergence_reopen_undo(
        request: ApprovalDivergenceReopenUndoRequest,
    ) -> dict[str, Any]:
        """Undo one reopen run for the files still waiting in Review with its proposal."""

        return _refusals_as_400(
            lambda: service.invoke(
                "review.approval_divergence.reopen.undo", _operation_arguments(request)
            )
        )

    # 0.8.63: approvals a failed Apply marked as used although it put the files back.
    @app.post("/v1/review/rolled-back-approvals/preview", tags=["review"], dependencies=[secured])
    def rolled_back_approvals_preview(
        request: RolledBackApprovalsPreviewRequest,
    ) -> dict[str, Any]:
        """Read-only: the files whose approval a failed Apply marked as used although it put
        the file back, the files left out with their reasons, and a confirmation_id."""

        return _refusals_as_400(
            lambda: service.invoke(
                "review.rolled_back_approvals.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/review/rolled-back-approvals/execute", tags=["review"], dependencies=[secured])
    def rolled_back_approvals_execute(
        request: RolledBackApprovalsExecuteRequest,
    ) -> dict[str, Any]:
        """Give the preview's files their approvals back (the database only; no file is
        written); undoable by run_id."""

        return _refusals_as_400(
            lambda: service.invoke(
                "review.rolled_back_approvals.execute", _operation_arguments(request)
            )
        )

    # 0.8.65: put back everything a stopped Bulk Apply wrote.
    @app.post("/v1/review/stopped-batch-undo/preview", tags=["review"], dependencies=[secured])
    def stopped_batch_undo_preview(request: StoppedBatchUndoPreviewRequest) -> dict[str, Any]:
        """Preview a grouped Review row or a stopped Bulk Apply by batch_undo_operation_id.
        Return the files newest first, any refusals and the confirmation_id."""

        return _refusals_as_400(
            lambda: service.invoke(
                "review.stopped_batch_undo.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/review/stopped-batch-undo/execute", tags=["review"], dependencies=[secured])
    def stopped_batch_undo_execute(request: StoppedBatchUndoExecuteRequest) -> dict[str, Any]:
        """Put back each still-written file through its own Undo, newest first; a file changed
        since is refused and listed, and the others are still put back."""

        return _refusals_as_400(
            lambda: service.invoke(
                "review.stopped_batch_undo.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/review/rolled-back-approvals/undo", tags=["review"], dependencies=[secured])
    def rolled_back_approvals_undo(request: RolledBackApprovalsUndoRequest) -> dict[str, Any]:
        """Mark the approvals one give-back run gave back as used again, exactly as before."""

        return _refusals_as_400(
            lambda: service.invoke(
                "review.rolled_back_approvals.undo", _operation_arguments(request)
            )
        )

    # 0.8.65 review: the covers approvals saved that a write applied and never embedded.
    @app.post("/v1/review/saved-covers/preview", tags=["review"], dependencies=[secured])
    def saved_covers_preview() -> dict[str, Any]:
        """Read-only: the saved covers still owed, each with what it waits for, and a
        confirmation_id."""

        return _refusals_as_400(lambda: service.invoke("review.saved_covers.preview", {}))

    @app.post("/v1/review/saved-covers/save", tags=["review"], dependencies=[secured])
    def saved_covers_save(request: SavedCoverSaveRequest) -> dict[str, Any]:
        """Save the cover chosen with an approval whose picture arrived after it."""

        return _refusals_as_400(
            lambda: service.invoke("review.saved_covers.save", _operation_arguments(request))
        )

    @app.post("/v1/review/saved-covers/catch-up", tags=["review"], dependencies=[secured])
    def saved_covers_catch_up() -> dict[str, Any]:
        """Write the owed covers an Apply's confirmation listed and that were held or failed."""

        return _refusals_as_400(lambda: service.invoke("review.saved_covers.catch_up", {}))

    @app.post("/v1/review/saved-covers/execute", tags=["review"], dependencies=[secured])
    def saved_covers_execute(request: SavedCoversExecuteRequest) -> dict[str, Any]:
        """Write the owed covers the preview offered, each through the verified cover write."""

        return _refusals_as_400(
            lambda: service.invoke("review.saved_covers.execute", _operation_arguments(request))
        )

    @app.get("/v1/review/recognition/get", tags=["review"], dependencies=[secured])
    def review_recognition_get(path: Path) -> dict[str, Any]:
        """Read saved AudD recognition evidence for one indexed track."""

        return _refusals_as_400(lambda: service.get_recognition_evidence(path))

    @app.get("/v1/review/why", tags=["review"], dependencies=[secured])
    def review_why(candidate_id: str | None = None, path: Path | None = None) -> dict[str, Any]:
        """Why one proposal is as it is: the structured document Review shows (read-only)."""

        return _refusals_as_400(
            lambda: service.get_review_why(candidate_id=candidate_id, path=path)
        )

    @app.get("/v1/review/release-corroboration", tags=["review"], dependencies=[secured])
    def review_release_corroboration(candidate_id: str) -> dict[str, Any]:
        """Read separately linked Wikidata release evidence for a Review proposal."""
        return _refusals_as_400(lambda: service.get_review_release_corroboration(candidate_id))

    @app.post("/v1/review/approve", tags=["review"], dependencies=[secured])
    def review_approve(request: ReviewDecisionRequest) -> dict[str, Any]:
        """Approve current values or renew an existing approval without writing media.

        A person must have listened first if a recording check is pending. The response then
        includes recording_accepted and a message explaining acceptance of the current file.
        """

        return service.approve(
            request.path,
            request.candidate_id,
            lock_filename=request.lock_filename,
            lock_title=request.lock_title,
            lock_artist=request.lock_artist,
            lock_album=request.lock_album,
            lock_date=request.lock_date,
            lock_genre=request.lock_genre,
            lock_composer=request.lock_composer,
            lock_producer=request.lock_producer,
            lock_publisher=request.lock_publisher,
            lock_album_artist=request.lock_album_artist,
            lock_track=request.lock_track,
            lock_disc=request.lock_disc,
            keep_genres=request.keep_genres,
            date_choice=request.date_choice,
            precondition=request.precondition,
            cover=request.cover,
            keep_current_cover=request.keep_current_cover,
            pending_cover_url=request.pending_cover_url,
        )

    @app.post("/v1/review/approve-as-is", tags=["review"], dependencies=[secured])
    def review_approve_as_is(request: ApproveAsIsRequest) -> dict[str, Any]:
        """Confirm tracks as they are: History gets approvals equal to their tags and the rows
        leave Review as Up to date. Nothing is written to the files."""

        return _refusals_as_400(
            lambda: service.invoke("review.approve_as_is", _operation_arguments(request))
        )

    @app.post("/v1/review/approvals/batch/preview", tags=["review"], dependencies=[secured])
    def review_approvals_batch_preview(request: ApprovalBatchPreview) -> dict[str, Any]:
        """Show the exact selected approvals without changing any rows or files."""
        return service.preview_review_approval_batch(request)

    @app.post("/v1/review/approvals/batch/record", tags=["review"], dependencies=[secured])
    def review_approvals_batch_record(request: ApprovalBatchRecord) -> dict[str, Any]:
        """Record the confirmed Review values together. A separate Apply writes files."""
        return service.record_review_approval_batch(request)

    @app.post("/v1/review/letters/preview", tags=["review"], dependencies=[secured])
    def review_letters_preview(
        request: LetterBatchRequest,
    ) -> dict[str, Any]:
        """Check one song for reversible spelling changes backed by its saved research."""
        return _refusals_as_400(
            lambda: service.invoke("review.letters.preview", _operation_arguments(request))
        )

    @app.post("/v1/review/letters/execute", tags=["review"], dependencies=[secured])
    def review_letters_execute(request: LetterExecuteRequest) -> dict[str, Any]:
        """Write only the proven repairs after confirmation, retaining the original for Undo."""
        return _refusals_as_400(
            lambda: service.invoke("review.letters.execute", _operation_arguments(request))
        )

    @app.post("/v1/review/approve-values", tags=["review"], dependencies=[secured])
    def review_approve_values(request: ReviewApproveValuesRequest) -> dict[str, Any]:
        """Approve explicit reviewer values with an evidence note without writing media.

        A person must have listened first if a recording check is pending. The response then
        includes recording_accepted and a message explaining acceptance of the current file.
        """

        try:
            return service.approve_values(
                request.path,
                evidence_note=request.evidence_note,
                title=request.title,
                artist=request.artist,
                album=request.album,
                album_artist=request.album_artist,
                date=request.date,
                genre=request.genre,
                composer=request.composer,
                producer=request.producer,
                publisher=request.publisher,
                track_number=request.track_number,
                track_total=request.track_total,
                disc_number=request.disc_number,
                disc_total=request.disc_total,
                lock_filename=request.lock_filename,
                lock_title=request.lock_title,
                lock_artist=request.lock_artist,
                lock_album=request.lock_album,
                lock_date=request.lock_date,
                lock_genre=request.lock_genre,
                lock_composer=request.lock_composer,
                lock_album_artist=request.lock_album_artist,
                lock_track=request.lock_track,
                lock_disc=request.lock_disc,
                release_candidate_id=request.release_candidate_id,
                bind_proposal=request.bind_proposal,
                clear=request.clear,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/review/approve-all", tags=["review"], dependencies=[secured])
    def review_approve_all() -> dict[str, Any]:
        """Approve current eligible proposals from recognized sources without writing media."""

        return service.approve_all()

    @app.post("/v1/review/approve-all/preview", tags=["review"], dependencies=[secured])
    def review_approve_all_preview() -> dict[str, Any]:
        return _refusals_as_400(lambda: service.invoke("review.approve_all.preview", {}))

    @app.post("/v1/review/approve-all/confirmed", tags=["review"], dependencies=[secured])
    def review_approve_all_confirmed(request: ReviewApproveAllRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("review.approve_all.confirmed", request.model_dump())
        )

    @app.post(
        "/v1/review/original-albums/recheck",
        tags=["review"],
        dependencies=[secured],
    )
    def review_recheck_original_albums() -> dict[str, Any]:
        """Deep Research every current Review track without writing media."""

        return service.recheck_original_albums()

    @app.get("/v1/review/proposal-quality", tags=["review"], dependencies=[secured])
    def review_proposal_quality() -> dict[str, Any]:
        """Return aggregate filename/proposal agreement without identifying track data."""

        return service.audit_proposal_quality()

    @app.post(
        "/v1/review/proposal-quality/recheck",
        tags=["review"],
        dependencies=[secured],
    )
    def review_proposal_quality_recheck() -> dict[str, Any]:
        """Deep Research filename-conflicting or original-album-risk Ready proposals."""

        return service.recheck_proposal_quality()

    @app.post("/v1/review/reject", tags=["review"], dependencies=[secured])
    def review_reject(request: ReviewRejectRequest) -> dict[str, Any]:
        return service.reject(
            request.path,
            request.candidate_id,
            reason=request.reason or "Kept unresolved through automation.",
            precondition=request.precondition,
        )

    @app.post("/v1/review/reject/batch", tags=["review"], dependencies=[secured])
    def review_reject_batch(request: ReviewRejectBatchRequest) -> dict[str, Any]:
        """Keep up to 50 selected proposals as they are in one transaction; no media."""

        return _refusals_as_400(
            lambda: service.reject_batch(
                [item.model_dump(mode="json") for item in request.selections],
                reason=request.reason,
            )
        )

    @app.post("/v1/review/queue/page", tags=["review"], dependencies=[secured])
    def review_queue_page(request: ReviewQueuePageRequest) -> dict[str, Any]:
        """Read one keyset page of the Review queue with ``recording_check_pending`` per row."""

        return _refusals_as_400(
            lambda: service.review_queue_page(
                state=request.state,
                facets=request.facets,
                search=request.search,
                sort=request.sort,
                descending=request.descending,
                cursor=request.cursor,
                limit=request.limit,
                include_counts=request.include_counts,
            )
        )

    # 0.8.62 (T0913): Review in a browser's native launch broker and its sessions. These routes
    # run no catalog operation (automation/interface_map.py, BROWSER_REVIEW_ROUTES): they serve
    # this server's in-memory browser sessions to the desktop and the terminal only.
    def native_only(request: Request) -> Any:
        runtime = browser_review
        if runtime is None:
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "browser_review_unavailable",
                    "message": (
                        "Review in a browser is not running on this server. Turn it on in "
                        "Settings, then restart the background server."
                    ),
                },
            )
        refusal = native_request_refusal(request)
        if refusal is not None:
            raise HTTPException(
                status_code=403, detail={"error": "native_only", "message": refusal}
            )
        return runtime

    @app.post("/v1/review-browser/launch", tags=["review"], dependencies=[secured])
    def review_browser_launch(
        request: Request, body: ReviewBrowserLaunchRequest, response: Response
    ) -> dict[str, Any]:
        """A one-time, 60-second launch of Review in a browser (never shown or logged)."""

        runtime = native_only(request)
        response.headers["Cache-Control"] = "no-store"
        return dict(
            _refusals_as_400(
                lambda: runtime.launch(
                    body.family,
                    desktop_apply=body.desktop_apply and request.state.desktop_writer_bound,
                    hello_available=body.hello_available,
                )
            )
        )

    @app.post("/v1/review-browser/apply/verification", tags=["review"], dependencies=[secured])
    async def review_browser_apply_verification(
        request: Request, response: Response
    ) -> dict[str, Any]:
        """Deliver and complete an exact desktop-bound browser Apply challenge."""

        runtime = native_only(request)
        response.headers["Cache-Control"] = "no-store"
        if not request.state.desktop_writer_bound:
            raise HTTPException(status_code=403, detail="Open Review from the writing server.")
        length = request.headers.get("content-length", "")
        if len(length) > 4 or not length.isascii() or not length.isdigit() or int(length) > 512:
            raise HTTPException(status_code=400, detail="Invalid verification request.")
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            raise HTTPException(status_code=400, detail="Invalid verification request.") from None
        if not isinstance(body, dict) or set(body) not in (
            {"desktop_review"},
            {"desktop_review", "challenge", "approved"},
        ):
            raise HTTPException(status_code=400, detail="Invalid verification request.")
        proof = body["desktop_review"]
        challenge = body.get("challenge")
        approved = body.get("approved", False)
        if (
            not isinstance(proof, str)
            or len(proof) != 43
            or not proof.isascii()
            or type(approved) is not bool
            or (
                "challenge" in body
                and (
                    not isinstance(challenge, str)
                    or len(challenge) != 43
                    or not challenge.isascii()
                )
            )
        ):
            raise HTTPException(status_code=400, detail="Invalid verification request.")
        try:
            result = await anyio.to_thread.run_sync(
                lambda: runtime.apply_challenge(proof, challenge=challenge, approved=approved)
            )
        except (ValueError, RuntimeError):
            raise HTTPException(
                status_code=409, detail="This verification is no longer open."
            ) from None
        return {"pending": result}

    @app.get("/v1/review-browser/status", tags=["review"], dependencies=[secured])
    def review_browser_status(request: Request) -> dict[str, Any]:
        """Whether Review in a browser is on and ready, and how many sessions are open."""

        runtime = native_only(request)
        return dict(runtime.status())

    @app.post("/v1/review-browser/sign-out", tags=["review"], dependencies=[secured])
    def review_browser_sign_out_all(request: Request) -> dict[str, Any]:
        """Sign out all browser sessions and invalidate every outstanding launch."""

        runtime = native_only(request)
        return dict(runtime.sign_out_all())

    @app.post("/v1/review/lyrics/preview", tags=["review"], dependencies=[secured])
    def review_lyrics_preview(request: LyricsPreviewRequest) -> dict[str, Any]:
        """Preview reviewed lyrics tags and an optional synced lyrics file."""
        return _refusals_as_400(
            lambda: service.invoke("review.lyrics.preview", _operation_arguments(request))
        )

    @app.post("/v1/review/lyrics/execute", tags=["review"], dependencies=[secured])
    def review_lyrics_execute(request: LyricsExecuteRequest) -> dict[str, Any]:
        """Write the exact reviewed lyrics and any confirmed synced lyrics file."""
        return _refusals_as_400(
            lambda: service.invoke("review.lyrics.execute", _operation_arguments(request))
        )

    @app.post("/v1/review/acoustid-contribution/preview", tags=["review"], dependencies=[secured])
    def review_acoustid_contribution_preview(
        request: AcoustIdContributionPreviewRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "review.acoustid_contribution.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/review/acoustid-contribution/execute", tags=["review"], dependencies=[secured])
    def review_acoustid_contribution_execute(
        request: AcoustIdContributionExecuteRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "review.acoustid_contribution.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/review/apply/preview", tags=["review"], dependencies=[secured])
    def review_apply_preview(request: ApplyPreviewRequest) -> dict[str, Any]:
        """Preview album date; flat naming keeps the current folder; track zero is unknown.
        A changed file must match its approved recording. A match refreshes its Library row.
        Otherwise the preview returns a source_changed refusal before any media write.

        A standardized name another file holds is skipped and named in filename_collision.
        companions lists exact moves and album image copies. path_change_hold explains a refusal.
        """

        return service.preview_review_apply(
            request.path,
            request.candidate_id,
            lock_filename=request.lock_filename,
            lock_title=request.lock_title,
            lock_artist=request.lock_artist,
            lock_album=request.lock_album,
            navidrome_write_now=request.navidrome_write_now,
        )

    @app.post("/v1/review/apply/execute", tags=["review"], dependencies=[secured])
    def review_apply_execute(request: ApplyRequest) -> dict[str, Any]:
        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        return service.execute_review_apply(
            request.path,
            request.candidate_id,
            confirmation_id=request.confirmation_id,
            source_removal_confirmation_id=request.source_removal_confirmation_id,
            playlist_exception_confirmation_id=request.playlist_exception_confirmation_id,
            lock_filename=request.lock_filename,
            lock_title=request.lock_title,
            lock_artist=request.lock_artist,
            lock_album=request.lock_album,
            saved_cover_decisions=request.saved_cover_decisions,
            withdraw_saved_cover_decisions=request.withdraw_saved_cover_decisions,
            navidrome_unread=request.navidrome_unread or "leave",
            navidrome_write_now=request.navidrome_write_now,
        )

    @app.post("/v1/review/undo/{operation_id}", tags=["review"], dependencies=[secured])
    def review_undo(
        operation_id: str,
        with_repairs: bool = False,
        navidrome_write_now: Literal["true", "false"] = "false",
    ) -> dict[str, Any]:
        """Undo one committed change. Set ``with_repairs`` to undo preceding repairs too.
        Only set ``navidrome_write_now=true`` if the user accepts losing plays for this Undo."""
        return service.undo_review_apply(
            operation_id,
            with_repairs=with_repairs,
            navidrome_write_now=navidrome_write_now == "true",
        )

    @app.post("/v1/artwork/album-covers", tags=["artwork"], dependencies=[secured])
    def artwork_album_covers(request: AlbumCoversRequest) -> dict[str, Any]:
        """Read the pictures, songs and kept covers of a Library album."""
        return _refusals_as_400(
            lambda: service.invoke("artwork.album_covers", _operation_arguments(request))
        )

    @app.post("/v1/artwork/discover", tags=["artwork"], dependencies=[secured])
    def artwork_discover(request: ArtworkDiscoverRequest) -> dict[str, Any]:
        """Search all exact editions bound to one immutable Review candidate.

        include_linked_discogs (null: the setting artwork_include_linked_discogs) always asks the
        Discogs releases the exact MusicBrainz releases link for their images (a pre-LP single's
        label scan), not only when fewer than three covers were found. reviewer_values (a values
        row's album) instead of candidate_id searches the reviewer's album and remembers its covers
        for the file (context_id).
        """
        if (request.candidate_id is None) == (request.reviewer_values is None):
            raise HTTPException(
                status_code=400, detail="candidate_id or reviewer_values (one of them) is required."
            )
        return _refusals_as_400(
            lambda: service.discover_artwork(
                request.path,
                request.candidate_id,
                include_linked_discogs=request.include_linked_discogs,
                reviewer_values=_reviewer_values(request.reviewer_values),
            )
        )

    @app.post("/v1/review/apply/bulk-preview", tags=["review"], dependencies=[secured])
    def review_apply_bulk_preview(request: BulkApplyRequest) -> dict[str, Any]:
        """Preview a batch of approved changes, including exact companion moves.

        Check changed files, refresh matched Library rows and list source_changed refusals.
        """

        return _refusals_as_400(
            lambda: service.invoke(
                "review.apply.bulk_preview", request.model_dump(exclude_defaults=True)
            )
        )

    @app.post("/v1/review/album/inspect", tags=["review"], dependencies=[secured])
    def review_album_inspect(request: AlbumReviewPathRequest) -> dict[str, Any]:
        """Read the album with ``recording_check_pending`` on each proposal."""
        return _refusals_as_400(
            lambda: service.invoke("review.album.inspect", _operation_arguments(request))
        )

    @app.post("/v1/review/album/approve", tags=["review"], dependencies=[secured])
    def review_album_approve(request: AlbumReviewRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("review.album.approve", _operation_arguments(request))
        )

    @app.post("/v1/review/album/apply/preview", tags=["review"], dependencies=[secured])
    def review_album_apply_preview(request: AlbumApplyPreviewRequest) -> dict[str, Any]:
        """Check the whole album, refreshing changed Library rows only on a recording match."""

        return _refusals_as_400(
            lambda: service.invoke("review.album.apply.preview", _operation_arguments(request))
        )

    @app.post("/v1/review/album/apply/execute", tags=["review"], dependencies=[secured])
    def review_album_apply_execute(request: AlbumApplyRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("review.album.apply.execute", _operation_arguments(request))
        )

    @app.post("/v1/review/apply/bulk-execute", tags=["review"], dependencies=[secured])
    def review_apply_bulk_execute(request: BulkApplyExecuteRequest) -> dict[str, Any]:
        """Execute the previewed plan and preserve completed writes when safe."""

        return _refusals_as_400(
            lambda: service.invoke(
                "review.apply.bulk_execute", request.model_dump(exclude_defaults=True)
            )
        )

    @app.post("/v1/review/bulk-undo/{operation_id}", tags=["review"], dependencies=[secured])
    def review_bulk_undo(
        operation_id: str,
        with_repairs: bool = False,
        navidrome_write_now: Literal["true", "false"] = "false",
    ) -> dict[str, Any]:
        """Undo a committed batch. Set ``with_repairs`` to undo preceding repairs too.
        Only set ``navidrome_write_now=true`` if the user accepts losing plays for this Undo."""

        return _refusals_as_400(
            lambda: service.undo_bulk_review_apply(
                operation_id,
                with_repairs=with_repairs,
                navidrome_write_now=navidrome_write_now == "true",
            )
        )

    @app.post("/v1/artwork/embed/preview", tags=["artwork"], dependencies=[secured])
    def artwork_embed_preview(request: ArtworkEmbedPreviewRequest) -> dict[str, Any]:
        """Prepare artwork for verified album tracks and preview enabled companion images.

        The cover is a discovered image (``provider_key`` and ``image_id``) or a reviewer-chosen
        ``image_path`` or ``image_url``. A reviewer image wins over a verified Apple collection's
        own cover; a download that does not match ``sha256`` is fetched once more past the image
        cache (``reviewed_image_refetched``); a failed Cover Art Archive original tries its
        thumbnails, the pinned one first. ``perceptual_hash`` (the viewed image's) accepts a
        pixel-equivalent download (``reviewed_cover_match``); a pin the reviewed-cover store keeps
        is answered from it (``reviewed_cover_from_store``).
        """
        if (
            request.image_path is None
            and request.image_url is None
            and (request.image_id is None or request.provider_key is None)
        ):
            raise HTTPException(
                status_code=400,
                detail="image_id and provider_key, or image_path, or image_url are required.",
            )
        return _refusals_as_400(
            lambda: service.preview_artwork_embed(
                request.path,
                request.candidate_id,
                scope=request.scope,
                **_artwork_image_kwargs(request),
                perceptual_hash=request.perceptual_hash,
            )
        )

    @app.post("/v1/artwork/embed/execute", tags=["artwork"], dependencies=[secured])
    def artwork_embed_execute(request: ArtworkRequest) -> dict[str, Any]:
        """Write confirmed artwork and its previewed companion images."""
        if (
            request.image_path is None
            and request.image_url is None
            and (request.image_id is None or request.provider_key is None)
        ) or request.confirmation_id is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    "confirmation_id and the previewed cover (image_id and provider_key, or "
                    "image_path, or image_url) are required."
                ),
            )
        confirmation_id = request.confirmation_id
        return _refusals_as_400(
            lambda: service.execute_artwork_embed(
                request.path,
                request.candidate_id,
                confirmation_id=confirmation_id,
                scope=request.scope,
                **_artwork_image_kwargs(request),
            )
        )

    @app.post("/v1/artwork/undo/{operation_id}", tags=["artwork"], dependencies=[secured])
    def artwork_undo(operation_id: str) -> dict[str, Any]:
        return service.undo_artwork(operation_id)

    # 0.7.70: a cover-only write of a reviewed cover, no candidate needed.
    @app.post("/v1/artwork/cover-only/preview", tags=["artwork"], dependencies=[secured])
    def artwork_cover_only_preview(request: CoverOnlyPreviewRequest) -> dict[str, Any]:
        """Preview a reviewed cover and enabled companion images without a Review candidate.

        The cover: a reviewer image_path or image_url (sha256, perceptual_hash), the sha256 of a
        cover the reviewed-cover store keeps, or a discovered provider_key and image_id (with
        reviewer_values, and its reviewed image_url and sha256). scope exact (default) binds
        only the file; cohort the files whose tags name its album and album artist.
        An untagged MP3 can receive its first cover. Check skipped_covers for unreadable
        tracks and their reasons. The anchor file must still be verifiable.
        """

        return _refusals_as_400(
            lambda: service.preview_cover_only(
                request.path,
                image_id=request.image_id,
                provider_key=request.provider_key,
                image_path=request.image_path,
                image_url=request.image_url,
                sha256=request.sha256,
                perceptual_hash=request.perceptual_hash,
                reviewer_values=_reviewer_values(request.reviewer_values),
                scope=request.scope,
                representative_kind=request.representative_kind,
                allow_small=request.allow_small,
                replace_larger_existing=request.replace_larger_existing,
                paths=request.paths,
                preserve_capped_original=request.preserve_capped_original,
                companion_copy_paths=request.companion_copy_paths,
            )
        )

    @app.post("/v1/artwork/cover-only/execute", tags=["artwork"], dependencies=[secured])
    def artwork_cover_only_execute(request: CoverOnlyRequest) -> dict[str, Any]:
        """Write the confirmed cover and any journaled companion images."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        confirmation_id = request.confirmation_id
        return _refusals_as_400(
            lambda: service.execute_cover_only(
                request.path,
                confirmation_id=confirmation_id,
                synchronize_plex=request.synchronize_plex,
            )
        )

    @app.post("/v1/artwork/cover-only/batch/execute", tags=["artwork"], dependencies=[secured])
    def artwork_cover_only_batch_execute(request: CoverOnlyBatchRequest) -> dict[str, Any]:
        """Start a run containing the exact confirmed album previews."""

        return _refusals_as_400(
            lambda: service.execute_cover_only_batch(
                [item.model_dump() for item in request.albums],
                raise_limits=request.raise_limits,
                selection_id=request.selection_id,
                synchronize_plex=request.synchronize_plex,
                transport="http",
            )
        )

    # 0.7.86: representative covers and the cover-upgrade path.
    @app.post("/v1/artwork/discover-representative", tags=["artwork"], dependencies=[secured])
    def artwork_discover_representative(request: DiscoverRepresentativeRequest) -> dict[str, Any]:
        """Representative cover images for a track whose release has no original cover.

        The file (path) and/or the texts (reviewer_values: title, artist, album, album_artist,
        date); kinds narrows artist_album, artist_photo, keyword_image, generated_text_cover or
        show_poster. With show posters enabled, exact act, venue and date evidence ranks first.
        Every candidate is labelled as representative. Nothing is written.
        generated_text (album_and_artist, artist_only, album_only) is what the generated text cover
        shows; the reviewer's texts win on it over the file's tags. keywords replace the
        keyword-image search's words; content_class weighs same-name acts
        (representative_cover_same_name_acts).
        """

        if request.path is None and request.reviewer_values is None:
            raise HTTPException(
                status_code=400, detail="path or reviewer_values (or both) is required."
            )
        values = (
            None
            if request.reviewer_values is None
            else request.reviewer_values.model_dump(exclude_none=True)
        )
        return _refusals_as_400(
            lambda: service.discover_representative_artwork(
                request.path,
                reviewer_values=values,
                kinds=None if request.kinds is None else list(request.kinds),
                generated_text=request.generated_text,
                keywords=request.keywords,
                content_class=request.content_class,
            )
        )

    @app.post("/v1/artwork/generated/render", tags=["artwork"], dependencies=[secured])
    def artwork_generated_render(request: GeneratedCoverRenderRequest) -> dict[str, Any]:
        """Read-only: draw a generated text cover (url mp3gen:text-cover/v1/... or spec {album,
        artist, year}) with the writer's own renderer: the PNG as png_base64 with width, height,
        sha256, perceptual_hash, embedded and pin_target; output_path also saves it (an absolute
        .png path; replace_existing to replace a file). An https or malformed url is a 400."""

        return _refusals_as_400(
            lambda: service.invoke("artwork.generated.render", _operation_arguments(request))
        )

    @app.post("/v1/artwork/cover-upgrades/list", tags=["artwork"], dependencies=[secured])
    def artwork_cover_upgrades_list(request: CoverUpgradesListRequest) -> dict[str, Any]:
        """Files whose current cover the journal marks representative or under the preferred
        minimum size (read-only)."""

        return _refusals_as_400(
            lambda: service.list_cover_upgrades(request.paths, limit=request.limit)
        )

    @app.post("/v1/artwork/cover-upgrades/check", tags=["artwork"], dependencies=[secured])
    def artwork_cover_upgrades_check(request: CoverUpgradesCheckRequest) -> dict[str, Any]:
        """Search the marked covers' albums again and report originals found (nothing written)."""

        return _refusals_as_400(
            lambda: service.check_cover_upgrades(request.paths, limit=request.limit)
        )

    # 0.7.69: cover-only retries of reviewed covers Full Auto could not obtain.
    @app.get("/v1/artwork/cover-retries", tags=["artwork"], dependencies=[secured])
    def artwork_cover_retries() -> dict[str, Any]:
        """The pending cover-only retries and the reviewed-cover store's summary."""

        return service.list_cover_retries()

    @app.post("/v1/artwork/cover-retries/preview", tags=["artwork"], dependencies=[secured])
    def artwork_cover_retries_preview(request: CoverRetriesPreviewRequest) -> dict[str, Any]:
        """Check the pending retries (ready, source_unavailable, source_changed) and bind them."""

        return _refusals_as_400(lambda: service.preview_cover_retries(request.paths))

    @app.post("/v1/artwork/cover-retries/execute", tags=["artwork"], dependencies=[secured])
    def artwork_cover_retries_execute(request: CoverRetriesRequest) -> dict[str, Any]:
        """Embed the confirmed retries' reviewed covers as cover-only writes (scope exact)."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        confirmation_id = request.confirmation_id
        return _refusals_as_400(
            lambda: service.execute_cover_retries(
                request.paths,
                confirmation_id=confirmation_id,
                synchronize_plex=request.synchronize_plex,
            )
        )

    @app.post("/v1/artwork/cover-retries/dismiss", tags=["artwork"], dependencies=[secured])
    def artwork_cover_retries_dismiss(request: CoverRetriesPreviewRequest) -> dict[str, Any]:
        """Remove pending retries by path without writing anything."""

        if not request.paths:
            raise HTTPException(status_code=400, detail="paths are required.")
        paths = request.paths
        return _refusals_as_400(lambda: service.dismiss_cover_retries(paths))

    @app.get("/v1/duplicates", tags=["duplicates"], dependencies=[secured])
    def duplicates(
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
        member_limit: Annotated[int, Query(ge=2, le=256)] = 256,
        sort_column: Annotated[int, Query(ge=0, le=4)] = 0,
        descending: bool = True,
    ) -> dict[str, Any]:
        return service.list_duplicates(
            limit=limit,
            offset=offset,
            member_limit=member_limit,
            sort_column=sort_column,
            descending=descending,
        )

    @app.post(
        "/v1/duplicates/verify/{fingerprint_digest}", tags=["duplicates"], dependencies=[secured]
    )
    def duplicates_verify(
        fingerprint_digest: str,
        paths: Annotated[list[str] | None, Query(max_length=256)] = None,
    ) -> dict[str, Any]:
        """One fingerprint group's exact bytes (``paths`` with a digest is refused: use the
        body form for named files)."""

        return _refusals_as_400(
            lambda: service.verify_duplicates(
                fingerprint_digest, paths=None if not paths else [Path(path) for path in paths]
            )
        )

    @app.post("/v1/duplicates/verify", tags=["duplicates"], dependencies=[secured])
    def duplicates_verify_paths(request: DuplicateVerifyPathsRequest) -> dict[str, Any]:
        """0.8.10: the exact bytes of two or more named Library files (or of a group)."""

        return _refusals_as_400(
            lambda: service.verify_duplicates(
                request.fingerprint_digest,
                paths=None if not request.paths else [Path(path) for path in request.paths],
            )
        )

    @app.post("/v1/duplicates/recycle/preview", tags=["duplicates"], dependencies=[secured])
    def duplicates_recycle_preview(request: DuplicateRecyclePreviewRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.preview_duplicate_recycle(
                request.fingerprint_digest,
                request.path,
                playlist_removal_choice=request.playlist_removal_choice,
            )
        )

    @app.post("/v1/duplicates/recycle/execute", tags=["duplicates"], dependencies=[secured])
    def duplicates_recycle_execute(request: DuplicateRecycleRequest) -> dict[str, Any]:
        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        confirmation_id = request.confirmation_id
        return _refusals_as_400(
            lambda: service.execute_duplicate_recycle(
                request.fingerprint_digest,
                request.path,
                confirmation_id=confirmation_id,
                playlist_successor=request.playlist_successor,
                playlist_removal_choice=request.playlist_removal_choice,
                playlist_exception_confirmation_id=request.playlist_exception_confirmation_id,
            )
        )

    @app.post(
        "/v1/duplicates/auto-deduplicate/preview",
        tags=["duplicates"],
        dependencies=[secured],
    )
    def auto_deduplicate_preview(request: AutoDeduplicatePreviewRequest) -> dict[str, Any]:
        return _refusals_as_400(lambda: service.preview_auto_deduplicate(limit=request.limit))

    @app.post(
        "/v1/duplicates/auto-deduplicate/execute",
        tags=["duplicates"],
        dependencies=[secured],
    )
    def auto_deduplicate_execute(request: AutoDeduplicateRequest) -> dict[str, Any]:
        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        confirmation_id = request.confirmation_id
        return _refusals_as_400(
            lambda: service.execute_auto_deduplicate(
                confirmation_id=confirmation_id, limit=request.limit
            )
        )

    @app.post("/v1/duplicates/restore/{operation_id}", tags=["duplicates"], dependencies=[secured])
    def duplicates_restore(operation_id: str) -> dict[str, Any]:
        return service.restore_duplicate(operation_id)

    @app.get("/v1/history", tags=["history"], dependencies=[secured])
    def history(limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> dict[str, Any]:
        return service.history(limit=limit)

    @app.post("/v1/history/activity", tags=["history"], dependencies=[secured])
    def history_activity(request: ActivityRequest) -> dict[str, Any]:
        """Read-only: the rows the desktop's Activity shows, one per thing done."""

        return _refusals_as_400(
            lambda: service.invoke("history.activity", _operation_arguments(request))
        )

    @app.post("/v1/history/activity/detail", tags=["history"], dependencies=[secured])
    def history_activity_detail(request: ActivityDetailRequest) -> dict[str, Any]:
        """Read-only: one Activity row's tracks and the verified steps of its journal."""

        return _refusals_as_400(
            lambda: service.invoke("history.activity.detail", _operation_arguments(request))
        )

    @app.post("/v1/history/recent-changes", tags=["history"], dependencies=[secured])
    def history_recent_changes(request: RecentChangesRequest) -> dict[str, Any]:
        """Read-only: the recent changes the desktop's Home shows, one row per applied batch."""

        return _refusals_as_400(
            lambda: service.invoke("history.recent_changes", _operation_arguments(request))
        )

    @app.get("/v1/history/recovery-attention", tags=["history"], dependencies=[secured])
    def history_recovery_attention(
        limit: Annotated[int, Query(ge=1, le=1000)] = 1000,
        earlier_failures: bool = False,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        """List recovery attention and optionally check one page of earlier failures."""

        return service.recovery_attention(
            limit=limit, earlier_failures=earlier_failures, offset=offset
        )

    @app.post(
        "/v1/history/recovery-attention/reconcile",
        tags=["history"],
        dependencies=[secured],
    )
    def history_recovery_attention_reconcile(
        request: RecoveryReconcileRequest,
    ) -> dict[str, Any]:
        """Finish eligible DB projections; never retry or authorize a media write."""

        return service.reconcile_recovery_attention(request.operation_ids)

    @app.post(f"{_ACOUSTID_LINK_PREFIX}/start", tags=["settings"], dependencies=[secured])
    def settings_acoustid_link_start(
        _request: AcoustIdLinkStartRequest | None = None,
    ) -> dict[str, Any]:
        return _refusals_as_400(service.start_acoustid_link)

    @app.post(f"{_ACOUSTID_LINK_PREFIX}/poll", tags=["settings"], dependencies=[secured])
    def settings_acoustid_link_poll(request: AcoustIdLinkRequest) -> dict[str, Any]:
        return _refusals_as_400(lambda: service.poll_acoustid_link(request.link_id))

    @app.post(f"{_ACOUSTID_LINK_PREFIX}/cancel", tags=["settings"], dependencies=[secured])
    def settings_acoustid_link_cancel(request: AcoustIdLinkRequest) -> dict[str, Any]:
        return _refusals_as_400(lambda: service.cancel_acoustid_link(request.link_id))

    @app.post(_CREDENTIAL_TEST_ROUTE, tags=["settings"], dependencies=[secured])
    def settings_credentials_test(request: CredentialTestRequest) -> CredentialTestResult:
        """Test a saved or built-in credential and report a safe result."""
        return service.test_stored_credential(request.provider)

    @app.post("/v1/history/file-recovery/retry", tags=["history"], dependencies=[secured])
    def history_file_recovery_retry(request: FileRecoveryRetryRequest) -> dict[str, Any]:
        """Retry one interrupted file operation after reconnecting its storage."""
        return _refusals_as_400(lambda: service.retry_file_recovery(request.operation_id))

    @app.post("/v1/history/sidecar-settlement/preview", tags=["history"], dependencies=[secured])
    def history_sidecar_settlement_preview(request: SidecarSettlementRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "history.sidecar_settlement.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/history/sidecar-settlement/execute", tags=["history"], dependencies=[secured])
    def history_sidecar_settlement_execute(
        request: SidecarSettlementExecuteRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "history.sidecar_settlement.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/history/sidecar-settlement/undo", tags=["history"], dependencies=[secured])
    def history_sidecar_settlement_undo(request: SidecarSettlementRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("history.sidecar_settlement.undo", _operation_arguments(request))
        )

    @app.post(
        "/v1/history/recovery-attention/keep-album-move/preview",
        tags=["history"],
        dependencies=[secured],
    )
    def history_recovery_attention_keep_album_move_preview(
        request: KeepAlbumMovePreviewRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "history.recovery_attention.keep_album_move.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/history/recovery-attention/keep-album-move",
        tags=["history"],
        dependencies=[secured],
    )
    def history_recovery_attention_keep_album_move(
        request: KeepAlbumMoveRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "history.recovery_attention.keep_album_move", _operation_arguments(request)
            )
        )

    @app.get("/v1/history/recovery-attention/check", tags=["history"], dependencies=[secured])
    def history_recovery_attention_check(
        operation_id: Annotated[str, Query(min_length=1, max_length=64)],
    ) -> dict[str, Any]:
        """Read-only (0.8.61): one recovery entry's files as they are now, for Check and
        resolve, and the ``facts_token`` its resolution needs."""

        return _refusals_as_400(lambda: service.check_recovery_attention(operation_id))

    @app.post("/v1/history/recovery-attention/resolve", tags=["history"], dependencies=[secured])
    def history_recovery_attention_resolve(request: RecoveryResolveRequest) -> dict[str, Any]:
        """Mark a checked entry as resolved (0.8.61): the journal only, never a file; refused
        when its facts changed since the check."""

        return _refusals_as_400(
            lambda: service.resolve_recovery_attention(request.operation_id, request.facts_token)
        )

    @app.post(
        "/v1/history/recovery-attention/resolve/undo", tags=["history"], dependencies=[secured]
    )
    def history_recovery_attention_resolve_undo(
        request: RecoveryResolveUndoRequest,
    ) -> dict[str, Any]:
        """Undo a Mark as resolved (0.8.61): the entry needs attention again."""

        return _refusals_as_400(
            lambda: service.undo_recovery_attention_resolution(request.operation_id)
        )

    @app.get("/v1/settings", tags=["settings"], dependencies=[secured])
    def settings() -> dict[str, Any]:
        return service.get_settings()

    @app.post("/v1/media-servers/refresh/preview", tags=["media servers"], dependencies=[secured])
    def media_servers_refresh_preview(request: MediaServerRefreshRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.preview_media_server_refresh(
                request.operation_ids, folder=request.folder
            )
        )

    @app.post("/v1/media-servers/refresh", tags=["media servers"], dependencies=[secured])
    def media_servers_refresh(request: MediaServerRefreshRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.refresh_media_servers(request.operation_ids, folder=request.folder)
        )

    @app.get("/v1/media-servers/lidarr/check", tags=["media servers"], dependencies=[secured])
    def media_servers_lidarr_check() -> dict[str, Any]:
        return service.check_lidarr_tag_settings()

    # 0.8.63: JRiver Media Center (automation/jriver_operations.py).
    @app.get("/v1/media-servers/jriver/test", tags=["media servers"], dependencies=[secured])
    def media_servers_jriver_test() -> dict[str, Any]:
        """Test the JRiver connection: certificate, version, log-in, a suggested mapping."""

        return _refusals_as_400(service.test_jriver)

    @app.get("/v1/media-servers/jriver/check", tags=["media servers"], dependencies=[secured])
    def media_servers_jriver_check() -> dict[str, Any]:
        """The read-only JRiver Check (best submitted as an operation run: it stops between
        folders)."""

        return _refusals_as_400(lambda: service.invoke("media_servers.jriver.check", {}))

    @app.post("/v1/media-servers/navidrome/scan", tags=["media servers"], dependencies=[secured])
    def media_servers_navidrome_scan() -> dict[str, Any]:
        """Scan now: one quick scan of everything in Navidrome and the proof that it ran (best
        submitted as an operation run: it can wait for a scan that is going on)."""

        return _refusals_as_400(lambda: service.invoke("media_servers.navidrome.scan", {}))

    @app.get("/v1/media-servers/waiting", tags=["media servers"], dependencies=[secured])
    def media_servers_waiting() -> dict[str, Any]:
        return service.media_servers_waiting()

    @app.post("/v1/media-servers/waiting/preview", tags=["media servers"], dependencies=[secured])
    def media_servers_waiting_preview(request: MediaServerWaitingPreviewRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.preview_media_servers_waiting(
                follow_up_ids=request.follow_up_ids, server=request.server
            )
        )

    @app.post("/v1/media-servers/waiting/send", tags=["media servers"], dependencies=[secured])
    def media_servers_waiting_send(request: MediaServerWaitingSendRequest) -> dict[str, Any]:
        """Send a confirmed preview (best submitted as an operation run: it stops between
        entries and Continue picks up at the first unfinished one)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.waiting.send", {"confirmation_id": request.confirmation_id}
            )
        )

    @app.post("/v1/media-servers/follow-up/undo", tags=["media servers"], dependencies=[secured])
    def media_servers_follow_up_undo(request: MediaServerFollowUpUndoRequest) -> dict[str, Any]:
        return _refusals_as_400(lambda: service.undo_media_server_follow_up(request.operation_id))

    @app.post("/v1/media-servers/history-copy", tags=["media servers"], dependencies=[secured])
    def media_servers_history_copy() -> dict[str, Any]:
        """Copy the ratings and plays now (best submitted as an operation run)."""

        return _refusals_as_400(lambda: service.invoke("media_servers.history_copy", {}))

    # 0.8.64: JRiver playlist repair (automation/jriver_playlist_operations.py).
    @app.post(
        "/v1/media-servers/jriver/playlists/repair/preview",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_jriver_playlists_repair_preview(
        request: JRiverPlaylistRepairPreviewRequest,
    ) -> dict[str, Any]:
        """Plan the JRiver playlist repair and bind it into one confirmation (read-only)."""

        arguments: dict[str, Any] = {"all_removals": request.all_removals}
        if request.playlist_ids is not None:
            arguments["playlist_ids"] = request.playlist_ids
        return _refusals_as_400(
            lambda: service.invoke("media_servers.jriver.playlists.repair.preview", arguments)
        )

    @app.post(
        "/v1/media-servers/jriver/playlists/repair/execute",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_jriver_playlists_repair_execute(
        request: JRiverPlaylistRepairExecuteRequest,
    ) -> dict[str, Any]:
        """Repair the confirmed JRiver playlists (best submitted as an operation run: it stops
        between playlists and Continue picks up at the first unfinished one)."""

        arguments: dict[str, Any] = {
            "confirmation_id": request.confirmation_id,
            "all_removals": request.all_removals,
        }
        if request.playlist_ids is not None:
            arguments["playlist_ids"] = request.playlist_ids
        return _refusals_as_400(
            lambda: service.invoke("media_servers.jriver.playlists.repair.execute", arguments)
        )

    @app.post(
        "/v1/media-servers/jriver/playlists/repair/undo",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_jriver_playlists_repair_undo(
        request: MediaServerFollowUpUndoRequest,
    ) -> dict[str, Any]:
        """Rebuild each repaired JRiver playlist exactly from its journaled order."""

        return _refusals_as_400(lambda: service.undo_jriver_playlist_repair(request.operation_id))

    @app.get(
        "/v1/media-servers/jriver/playlists/journal",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_jriver_playlists_journal(
        operation_id: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        """The JRiver playlist repairs and their playlists (read-only)."""

        return _refusals_as_400(
            lambda: service.jriver_playlist_journal(operation_id=operation_id, limit=limit)
        )

    # 0.8.63: Kodi (automation/kodi_operations.py).
    @app.get("/v1/media-servers/kodi/test", tags=["media servers"], dependencies=[secured])
    def media_servers_kodi_test(device: str | None = None) -> dict[str, Any]:
        """Test one Kodi device: certificate, version, the web-server user, a mapping."""

        return _refusals_as_400(lambda: service.test_kodi(device=device))

    @app.get("/v1/media-servers/kodi/check", tags=["media servers"], dependencies=[secured])
    def media_servers_kodi_check(device: str | None = None) -> dict[str, Any]:
        """The read-only Kodi Check (best submitted as an operation run)."""

        arguments = {} if device is None else {"device": device}
        return _refusals_as_400(lambda: service.invoke("media_servers.kodi.check", arguments))

    @app.post(
        "/v1/media-servers/kodi/album-covers/check",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_album_covers_check(
        request: KodiAlbumCoverCheckRequest,
    ) -> dict[str, Any]:
        """Check mapped folders locally. Submit a run for progress and cancellation."""
        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.album_covers.check", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/media-servers/kodi/album-covers/preview",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_album_covers_preview(
        request: KodiAlbumCoverPreviewRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.album_covers.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/media-servers/kodi/album-covers/execute",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_album_covers_execute(
        request: KodiAlbumCoverExecuteRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.album_covers.execute", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/media-servers/kodi/album-covers/undo",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_album_covers_undo(
        request: KodiAlbumCoverUndoRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.album_covers.undo", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/media-servers/kodi/album-covers/group/preview",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_album_covers_group_preview(
        request: KodiAlbumCoverGroupRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.album_covers.group.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/media-servers/kodi/album-covers/group/execute",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_album_covers_group_execute(
        request: KodiAlbumCoverExecuteRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.album_covers.group.execute", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/media-servers/kodi/album-covers/group/undo/preview",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_album_covers_group_undo_preview(
        request: KodiAlbumCoverGroupUndoRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.album_covers.group.undo.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/media-servers/kodi/album-covers/group/undo/execute",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_album_covers_group_undo_execute(
        request: KodiAlbumCoverExecuteRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.album_covers.group.undo.execute", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/media-servers/kodi/album-covers/scan/preview",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_album_covers_scan_preview(
        request: KodiAlbumCoverScanRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.album_covers.scan.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/media-servers/kodi/album-covers/scan",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_album_covers_scan(
        request: KodiAlbumCoverExecuteRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.album_covers.scan", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/media-servers/kodi/playlists/repair/preview",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_playlists_repair_preview(
        request: KodiPlaylistCheckRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(lambda: service.preview_kodi_playlist_files(request.device))

    @app.post(
        "/v1/media-servers/kodi/playlists/repair/execute",
        tags=["media servers"],
        dependencies=[secured],
    )
    def media_servers_kodi_playlists_repair_execute(
        request: KodiPlaylistRepairRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.repair_kodi_playlist_files(request.device, request.confirmation_id)
        )

    @app.post(
        "/v1/media-servers/kodi/clean/preview", tags=["media servers"], dependencies=[secured]
    )
    def media_servers_kodi_clean_preview(request: KodiCleanPreviewRequest) -> dict[str, Any]:
        """Preview Kodi's Clean: the exact songs it would remove, or why it is refused."""

        return _refusals_as_400(
            lambda: service.preview_kodi_clean(device=request.device, every_song=request.every_song)
        )

    @app.post("/v1/media-servers/kodi/clean", tags=["media servers"], dependencies=[secured])
    def media_servers_kodi_clean(request: KodiCleanRequest) -> dict[str, Any]:
        """Run a previewed Kodi Clean (best submitted as an operation run)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.clean",
                {
                    "confirmation_id": request.confirmation_id,
                    "deleted_folders": request.deleted_folders,
                },
            )
        )

    @app.post(
        "/v1/media-servers/kodi/covers/preview", tags=["media servers"], dependencies=[secured]
    )
    def media_servers_kodi_covers_preview(request: KodiCoversPreviewRequest) -> dict[str, Any]:
        """Preview a refresh of one folder's cached covers in Kodi."""

        return _refusals_as_400(
            lambda: service.preview_kodi_covers(request.folder, device=request.device)
        )

    @app.post(
        "/v1/media-servers/kodi/covers/refresh", tags=["media servers"], dependencies=[secured]
    )
    def media_servers_kodi_covers_refresh(request: KodiConfirmationRequest) -> dict[str, Any]:
        """Drop the previewed cached covers (best submitted as an operation run)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "media_servers.kodi.covers.refresh", {"confirmation_id": request.confirmation_id}
            )
        )

    @app.patch("/v1/settings", tags=["settings"], dependencies=[secured])
    def settings_update(request: SettingsUpdateRequest) -> dict[str, Any]:
        """Save validated settings. Paid recognition settings and enabling Last.fm covers
        require desktop confirmation.
        """

        # 0.7.71: an unknown, retired or invalid setting is a 400, as on the generic route.
        # 0.7.88 (part A): a recovery limit above the proposal is saved; the result's warnings
        # say so.
        return _refusals_as_400(lambda: service.update_settings(request.changes))

    @app.get("/v1/settings/presets", tags=["settings"], dependencies=[secured])
    def settings_presets() -> dict[str, Any]:
        """Starting profiles, read-only write_safety previews and changes from the chosen one."""

        return service.settings_presets_report()

    @app.get("/v1/settings/profiles", tags=["settings"], dependencies=[secured])
    def settings_profile_named_list(name: str | None = None) -> dict[str, Any]:
        """List saved profiles and changes from the selected baseline."""
        return _refusals_as_400(lambda: service.list_named_settings_profiles(name))

    @app.post("/v1/settings/profiles", tags=["settings"], dependencies=[secured])
    def settings_profile_named_save(request: NamedSettingsProfileRequest) -> dict[str, Any]:
        """Save current portable preferences as a new profile."""
        return _refusals_as_400(lambda: service.save_named_settings_profile(request.name))

    @app.post("/v1/settings/profiles/preview-load", tags=["settings"], dependencies=[secured])
    def settings_profile_named_preview_load(
        request: NamedSettingsProfileRequest,
    ) -> dict[str, Any]:
        """Preview the changes from selecting a saved profile."""
        return _refusals_as_400(lambda: service.preview_named_settings_profile(request.name))

    @app.post("/v1/settings/profiles/load", tags=["settings"], dependencies=[secured])
    def settings_profile_named_load(request: NamedSettingsProfileLoadRequest) -> dict[str, Any]:
        """Load the exact confirmed saved profile."""
        return _refusals_as_400(
            lambda: service.load_named_settings_profile(
                request.name, confirmation_id=request.confirmation_id
            )
        )

    @app.post("/v1/settings/try-rules", tags=["settings"], dependencies=[secured])
    def settings_try_rules(request: TryRulesRequest) -> dict[str, Any]:
        """Compare the selection with saved and unsaved rules, using saved evidence."""
        return _refusals_as_400(lambda: service.try_rules(request.record_ids, request.changes))

    @app.post("/v1/settings/conflicts", tags=["settings"], dependencies=[secured])
    def settings_conflicts_of_changes(request: SettingsConflictsRequest) -> dict[str, Any]:
        """The rules' precedence and every conflict the saved settings, or ``changes`` not yet
        saved, allow (precedence, inert, unresolvable); read-only."""

        return _refusals_as_400(lambda: service.rule_conflict_report(changes=request.changes))

    @app.post("/v1/settings/recovery-limit", tags=["settings"], dependencies=[secured])
    def settings_recovery_limit(request: RecoveryLimitRequest) -> dict[str, Any]:
        """Measure the recovery folder and volume and propose a limit (read-only); ``changes``
        judges recovery-limit settings not yet saved."""

        return _refusals_as_400(
            lambda: service.recovery_limit_report(changes=request.changes, refresh=request.refresh)
        )

    @app.post("/v1/artwork/artist-images/discover", tags=["artwork"], dependencies=[secured])
    def artwork_artist_images_discover(request: ArtistImagesDiscoverRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("artwork.artist_images.discover", _operation_arguments(request))
        )

    @app.post("/v1/artwork/artist-images/thumbnail", tags=["artwork"], dependencies=[secured])
    def artwork_artist_images_thumbnail(request: ArtistImagesThumbnailRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("artwork.artist_images.thumbnail", _operation_arguments(request))
        )

    @app.post("/v1/artwork/artist-images/preview", tags=["artwork"], dependencies=[secured])
    def artwork_artist_images_preview(request: ArtistImagesPreviewRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("artwork.artist_images.preview", _operation_arguments(request))
        )

    @app.post("/v1/artwork/artist-images/execute", tags=["artwork"], dependencies=[secured])
    def artwork_artist_images_execute(request: ArtistImagesExecuteRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("artwork.artist_images.execute", _operation_arguments(request))
        )

    @app.post("/v1/artwork/artist-images/undo", tags=["artwork"], dependencies=[secured])
    def artwork_artist_images_undo(request: ArtistImagesUndoRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("artwork.artist_images.undo", _operation_arguments(request))
        )

    @app.post("/v1/plex/nfo/audit", tags=["plex"], dependencies=[secured])
    def plex_nfo_audit(request: PlexNfoAuditRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke("plex.nfo.audit", _operation_arguments(request))
        )

    @app.post("/v1/plex/nfo/preview", tags=["plex"], dependencies=[secured])
    def plex_nfo_preview(request: PlexNfoPreviewRequest) -> dict[str, Any]:
        """Preview a local artist or album sidecar."""
        return _refusals_as_400(
            lambda: service.invoke("plex.nfo.preview", _operation_arguments(request))
        )

    @app.post("/v1/plex/nfo/execute", tags=["plex"], dependencies=[secured])
    def plex_nfo_execute(request: PlexNfoExecuteRequest) -> dict[str, Any]:
        """Publish the exact confirmed sidecar."""
        return _refusals_as_400(
            lambda: service.invoke("plex.nfo.execute", _operation_arguments(request))
        )

    @app.post("/v1/plex/nfo/undo", tags=["plex"], dependencies=[secured])
    def plex_nfo_undo(request: PlexNfoUndoRequest) -> dict[str, Any]:
        """Undo the exact committed sidecar."""
        return _refusals_as_400(
            lambda: service.invoke("plex.nfo.undo", _operation_arguments(request))
        )

    @app.post("/v1/plex/nfo/check", tags=["plex"], dependencies=[secured])
    def plex_nfo_check(request: PlexNfoCheckRequest) -> dict[str, Any]:
        """Compare current Plex metadata with one committed music sidecar."""
        return _refusals_as_400(
            lambda: service.invoke("plex.nfo.check", _operation_arguments(request))
        )

    @app.get("/v1/plex/status", tags=["plex"], dependencies=[secured])
    def plex_status() -> dict[str, Any]:
        """Test Plex while leaving library-wide metadata preferences unchanged."""

        return service.plex_status()

    @app.get("/v1/plex/libraries", tags=["plex"], dependencies=[secured])
    def plex_libraries() -> dict[str, Any]:
        return service.list_plex_libraries()

    # 0.9.7: the automatic Plex follow-up, why each file still needs you, and Keep Plex's artist.
    @app.get("/v1/plex/followup", tags=["plex"], dependencies=[secured])
    def plex_followup(limit: Annotated[int, Query(ge=1, le=1_000)] = 500) -> dict[str, Any]:
        """List the songs waiting for approval in prepare mode or pending automatic updates."""

        return _refusals_as_400(lambda: service.plex_followup(limit=limit))

    @app.post("/v1/plex/followup/keep-artist", tags=["plex"], dependencies=[secured])
    def plex_followup_keep_artist(request: PlexFollowUpPathsRequest) -> dict[str, Any]:
        """Keep the artist Plex lists these files under; nothing in Plex or the files changes."""

        return _refusals_as_400(lambda: service.keep_plex_followup_artist(request.paths))

    @app.post("/v1/plex/followup/reopen", tags=["plex"], dependencies=[secured])
    def plex_followup_reopen(request: PlexFollowUpPathsRequest) -> dict[str, Any]:
        """Undo Keep Plex's artist: the follow-up asks about these files again."""

        return _refusals_as_400(lambda: service.reopen_plex_followup_artist(request.paths))

    # 0.8.64: Plex plays for the Genre explorer.
    @app.post("/v1/plex/plays/read", tags=["plex"], dependencies=[secured])
    def plex_plays_read(request: PlexPlaysReadRequest | None = None) -> dict[str, Any]:
        """Read Plex's plays now, in the background (read-only for Plex). An optional
        ``{"again": true}`` body reads all plays again."""

        return service.read_plex_plays(again=request is not None and request.again)

    @app.get("/v1/plex/plays/status", tags=["plex"], dependencies=[secured])
    def plex_plays_status() -> dict[str, Any]:
        """Read-only: the last read of Plex plays and what runs now."""

        return service.plex_plays_status()

    @app.post("/v1/plex/plays/pause", tags=["plex"], dependencies=[secured])
    def plex_plays_pause() -> dict[str, Any]:
        """Pause the full Plex plays read after the current page."""
        return service.pause_plex_plays()

    @app.post("/v1/plex/plays/continue", tags=["plex"], dependencies=[secured])
    def plex_plays_continue() -> dict[str, Any]:
        """Start the paused full Plex plays read again from the first page."""
        return service.continue_plex_plays()

    # 0.8.64 (review T1011f): Cancel for Read all plays again.
    @app.post("/v1/plex/plays/cancel", tags=["plex"], dependencies=[secured])
    def plex_plays_cancel() -> dict[str, Any]:
        """Cancel the Read all plays again running in this program (between pages; nothing
        is published and the plays already read stay)."""

        return service.cancel_plex_plays()

    @app.post("/v1/plex/compare", tags=["plex"], dependencies=[secured])
    def plex_compare(request: PlexCompareRequest) -> dict[str, Any]:
        """Preflight the stored token/server, then compare exact file and Plex metadata."""

        return service.compare_plex(request.paths)

    @app.post("/v1/plex/misfiled", tags=["plex"], dependencies=[secured])
    def plex_misfiled(request: PlexMisfiledRequest) -> dict[str, Any]:
        """List verified real-artist tracks that Plex still files under Various Artists."""

        return service.list_plex_misfiled(request.paths, roots=request.roots, limit=request.limit)

    @app.post("/v1/plex/sync/preview", tags=["plex"], dependencies=[secured])
    def plex_sync_preview(request: PlexSyncPreviewRequest) -> dict[str, Any]:
        """Preflight and preview; request cancellation is owned by the API client."""

        return service.invoke("plex.sync.preview", _plex_sync_arguments(request))

    @app.post("/v1/plex/sync/execute", tags=["plex"], dependencies=[secured])
    def plex_sync_execute(request: PlexSyncScopeRequest) -> dict[str, Any]:
        """Send the confirmed changes. Use album_merge in leave_out to keep an album split."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        return service.invoke(
            "plex.sync.execute",
            {**_plex_sync_arguments(request), "confirmation_id": request.confirmation_id},
        )

    @app.post("/v1/plex/folder-sync/preview", tags=["plex"], dependencies=[secured])
    def plex_folder_sync_preview(request: PlexFolderSyncPreviewRequest) -> dict[str, Any]:
        """Preview recursive synchronization for complete available saved roots."""

        return service.preview_plex_folder_sync(request.roots)

    @app.post("/v1/plex/folder-sync/execute", tags=["plex"], dependencies=[secured])
    def plex_folder_sync_execute(request: PlexFolderSyncRequest) -> dict[str, Any]:
        """Sync confirmed folders. Use album_merge in leave_out to keep an album split."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        arguments: dict[str, Any] = {
            "roots": [str(root) for root in request.roots],
            "confirmation_id": request.confirmation_id,
        }
        if request.leave_out is not None:
            arguments["leave_out"] = request.leave_out
        return service.invoke("plex.folder_sync.execute", arguments)

    # 0.7.43: folder-level album art in mixed-album folders.
    @app.post("/v1/library/folder-art/audit", tags=["library"], dependencies=[secured])
    def folder_art_audit(request: FolderArtAuditRequest) -> dict[str, Any]:
        """Audit folder images and albums. Configured intake folders are held for manual work."""

        return service.audit_folder_art(
            request.paths,
            roots=request.roots,
            excluded_roots=request.excluded_roots,
            classification=request.classification,
            limit=request.limit,
            offset=request.offset,
        )

    @app.post("/v1/library/folder-art/quarantine/preview", tags=["library"], dependencies=[secured])
    def folder_art_quarantine_preview(request: FolderArtQuarantinePreviewRequest) -> dict[str, Any]:
        """Bind eligible mixed-album images, excluding intake folders and their subfolders."""

        return service.preview_folder_art_quarantine(
            request.folders, excluded_roots=request.excluded_roots
        )

    @app.post("/v1/library/folder-art/quarantine/execute", tags=["library"], dependencies=[secured])
    def folder_art_quarantine_execute(request: FolderArtQuarantineRequest) -> dict[str, Any]:
        """Move an unchanged preview's images to managed recovery or the Recycle Bin."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        return service.execute_folder_art_quarantine(
            request.folders,
            confirmation_id=request.confirmation_id,
            excluded_roots=request.excluded_roots,
        )

    @app.post("/v1/library/folder-art/restore", tags=["library"], dependencies=[secured])
    def folder_art_restore(request: FolderArtRestoreRequest) -> dict[str, Any]:
        """Undo a quarantine batch or folder operation from verified managed recovery."""

        return service.restore_folder_art(request.operation_id)

    @app.post("/v1/plex/folder-art/repair/preview", tags=["plex"], dependencies=[secured])
    def plex_folder_art_repair_preview(
        request: PlexFolderArtRepairPreviewRequest,
    ) -> dict[str, Any]:
        """Plan each Plex album's own poster for tracks in these folders (read-only)."""

        return service.preview_plex_folder_art_repair(request.folders)

    @app.post("/v1/plex/folder-art/repair/execute", tags=["plex"], dependencies=[secured])
    def plex_folder_art_repair_execute(request: PlexFolderArtRepairRequest) -> dict[str, Any]:
        """Upload embedded covers or refresh albums, then verify each poster by content."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        return service.execute_plex_folder_art_repair(
            request.folders, confirmation_id=request.confirmation_id
        )

    # 0.7.44: Plex artists that list the same album more than once.
    @app.post("/v1/plex/album-duplicates/audit", tags=["plex"], dependencies=[secured])
    def plex_album_duplicates_audit(request: PlexAlbumDuplicateAuditRequest) -> dict[str, Any]:
        """Read-only: duplicate album containers, their cause, primary or keep-separate reason."""

        return service.audit_plex_album_duplicates(
            artists=request.artists,
            artist_rating_keys=request.artist_rating_keys,
            status=request.status,
            limit=request.limit,
            offset=request.offset,
            details=request.details,
            max_tag_reads=request.max_tag_reads,
            refresh=request.refresh,
            report=request.report,
        )

    @app.post(
        "/v1/plex/album-duplicates/consolidate/preview", tags=["plex"], dependencies=[secured]
    )
    def plex_album_consolidation_preview(
        request: PlexAlbumConsolidationPreviewRequest,
    ) -> dict[str, Any]:
        """Bind 1-256 groups' containers, track keys and primary into a confirmation id."""

        return service.preview_plex_album_consolidation(request.group_ids, scope=request.scope)

    @app.post(
        "/v1/plex/album-duplicates/consolidate/execute", tags=["plex"], dependencies=[secured]
    )
    def plex_album_consolidation_execute(
        request: PlexAlbumConsolidationRequest,
    ) -> dict[str, Any]:
        """Re-read, refuse on change, journal, merge into the primary and verify."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        return service.execute_plex_album_consolidation(
            request.group_ids, confirmation_id=request.confirmation_id, scope=request.scope
        )

    @app.post("/v1/plex/album-duplicates/journal", tags=["plex"], dependencies=[secured])
    def plex_album_merge_journal(request: PlexAlbumMergeJournalRequest) -> dict[str, Any]:
        """Read-only: the duplicate-album merge journal, newest first."""

        return service.plex_album_merge_journal(limit=request.limit, group_id=request.group_id)

    # 0.7.62: Plex artist items against their tracks' tags.
    @app.post("/v1/plex/artists/audit", tags=["plex"], dependencies=[secured])
    def plex_artists_audit(request: PlexArtistAuditRequest) -> dict[str, Any]:
        """Read-only: every Plex artist item's class, identities and planned repair."""

        return _refusals_as_400(
            lambda: service.audit_plex_artists(
                classes=request.classes,
                query=request.query,
                rating_keys=request.rating_keys,
                repairable_only=request.repairable_only,
                limit=request.limit,
                offset=request.offset,
                report=request.report,
                refresh=request.refresh,
            )
        )

    @app.post("/v1/plex/artists/repair/preview", tags=["plex"], dependencies=[secured])
    def plex_artists_repair_preview(request: PlexArtistRepairPreviewRequest) -> dict[str, Any]:
        """Bind 1-256 items' state (title, sort title, guid, locks, tracks) and plans."""

        return _refusals_as_400(lambda: service.preview_plex_artist_repair(request.rating_keys))

    @app.post("/v1/plex/artists/repair/execute", tags=["plex"], dependencies=[secured])
    def plex_artists_repair_execute(request: PlexArtistRepairRequest) -> dict[str, Any]:
        """Re-plan, refuse on change, journal, repair and verify each item."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        confirmation_id = request.confirmation_id
        return _refusals_as_400(
            lambda: service.execute_plex_artist_repair(
                request.rating_keys, confirmation_id=confirmation_id
            )
        )

    @app.post("/v1/plex/sync/undo", tags=["plex"], dependencies=[secured])
    def plex_sync_undo(request: PlexArtistRepairUndoRequest) -> dict[str, Any]:
        """Restore the unchanged fields of one confirmed Plex update."""
        return _refusals_as_400(
            lambda: service.invoke("plex.sync.undo", _operation_arguments(request))
        )

    @app.post("/v1/plex/artists/repair/undo", tags=["plex"], dependencies=[secured])
    def plex_artists_repair_undo(request: PlexArtistRepairUndoRequest) -> dict[str, Any]:
        """Undo one repair or a batch: previous titles, locks and agent matches."""

        return _refusals_as_400(lambda: service.undo_plex_artist_repair(request.operation_id))

    @app.post("/v1/plex/artists/journal", tags=["plex"], dependencies=[secured])
    def plex_artists_journal(request: PlexArtistJournalRequest) -> dict[str, Any]:
        """Read-only: the Plex artist repair journal, newest first."""

        return _refusals_as_400(
            lambda: service.plex_artist_repair_journal(
                limit=request.limit, rating_key=request.rating_key, batch_id=request.batch_id
            )
        )

    # 0.7.97 part B: agent matches of same-named acts.
    @app.post("/v1/plex/artists/agent-mismatch/audit", tags=["plex"], dependencies=[secured])
    def plex_artists_agent_mismatch_audit(request: PlexAgentMismatchAuditRequest) -> dict[str, Any]:
        """Read-only: artists whose agent match names another act than their files."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.artists.agent_mismatch.audit", _operation_arguments(request)
            )
        )

    @app.post("/v1/plex/artists/agent-mismatch/preview", tags=["plex"], dependencies=[secured])
    def plex_artists_agent_mismatch_preview(
        request: PlexAgentMismatchPreviewRequest,
    ) -> dict[str, Any]:
        """Read-only: each mismatch's fix (match to the right agent entry, else unmatch)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.artists.agent_mismatch.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/plex/artists/agent-mismatch/execute", tags=["plex"], dependencies=[secured])
    def plex_artists_agent_mismatch_execute(
        request: PlexAgentMismatchExecuteRequest,
    ) -> dict[str, Any]:
        """Apply an unchanged preview's fixes, journaled and read back."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.artists.agent_mismatch.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/plex/artists/agent-mismatch/undo", tags=["plex"], dependencies=[secured])
    def plex_artists_agent_mismatch_undo(request: PlexAgentMismatchUndoRequest) -> dict[str, Any]:
        """Match each fixed artist to the agent guid it had again."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.artists.agent_mismatch.undo", _operation_arguments(request)
            )
        )

    @app.post("/v1/plex/artists/agent-mismatch/journal", tags=["plex"], dependencies=[secured])
    def plex_artists_agent_mismatch_journal(
        request: PlexAgentMismatchJournalRequest,
    ) -> dict[str, Any]:
        """Read-only: the agent-match fix journal."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.artists.agent_mismatch.journal", _operation_arguments(request)
            )
        )

    # 0.7.98 part B: the files' contradicting MusicBrainz artist ids.
    @app.post(
        "/v1/plex/artists/agent-mismatch/file-ids/preview", tags=["plex"], dependencies=[secured]
    )
    def plex_artists_agent_mismatch_file_ids_preview(
        request: PlexAgentFileIdsPreviewRequest,
    ) -> dict[str, Any]:
        """Read-only: plan rewriting files' wrong MusicBrainz artist ids to the chosen match's."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.artists.agent_mismatch.file_ids.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/plex/artists/agent-mismatch/file-ids/execute", tags=["plex"], dependencies=[secured]
    )
    def plex_artists_agent_mismatch_file_ids_execute(
        request: PlexAgentFileIdsExecuteRequest,
    ) -> dict[str, Any]:
        """Write an unchanged file-id preview through the metadata transaction (Undo)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.artists.agent_mismatch.file_ids.execute", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/plex/artists/agent-mismatch/file-ids/undo", tags=["plex"], dependencies=[secured]
    )
    def plex_artists_agent_mismatch_file_ids_undo(
        request: PlexAgentFileIdsUndoRequest,
    ) -> dict[str, Any]:
        """Restore one file-id rewrite's files from their verified backups."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.artists.agent_mismatch.file_ids.undo", _operation_arguments(request)
            )
        )

    # 0.7.99: joint credits whose MusicBrainz ids name one member.
    @app.post("/v1/library/joint-credit-ids/audit", tags=["library"], dependencies=[secured])
    def library_joint_credit_ids_audit(request: JointCreditIdsAuditRequest) -> dict[str, Any]:
        """Read-only: joint album-artist credits whose MusicBrainz ids name fewer acts."""

        return _refusals_as_400(
            lambda: service.invoke("library.joint_credit_ids.audit", _operation_arguments(request))
        )

    @app.post("/v1/library/joint-credit-ids/preview", tags=["library"], dependencies=[secured])
    def library_joint_credit_ids_preview(request: JointCreditIdsPreviewRequest) -> dict[str, Any]:
        """Read-only: plan rewriting the files' ids to the full joint credit's."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.joint_credit_ids.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/joint-credit-ids/execute", tags=["library"], dependencies=[secured])
    def library_joint_credit_ids_execute(request: JointCreditIdsExecuteRequest) -> dict[str, Any]:
        """Write an unchanged joint-credit id preview through the metadata transaction."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.joint_credit_ids.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/joint-credit-ids/undo", tags=["library"], dependencies=[secured])
    def library_joint_credit_ids_undo(request: JointCreditIdsUndoRequest) -> dict[str, Any]:
        """Restore one joint-credit id rewrite's files from their verified backups."""

        return _refusals_as_400(
            lambda: service.invoke("library.joint_credit_ids.undo", _operation_arguments(request))
        )

    # 0.7.98 part B: audio files of formats BeatNeat does not read.
    @app.post("/v1/library/unsupported-audio/list", tags=["library"], dependencies=[secured])
    def library_unsupported_audio_list(request: UnsupportedAudioListRequest) -> dict[str, Any]:
        """Read-only: the audio files a scan found that BeatNeat does not read."""

        return _refusals_as_400(
            lambda: service.invoke("library.unsupported_audio.list", _operation_arguments(request))
        )

    @app.post("/v1/library/albums/completeness/audit", tags=["library"], dependencies=[secured])
    def library_albums_completeness_audit(request: AlbumCompletenessAuditRequest) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "library.albums.completeness.audit", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/library/albums/add-to-musicbrainz/prepare", tags=["library"], dependencies=[secured]
    )
    def library_albums_add_to_musicbrainz_prepare(
        request: AlbumAddToMusicBrainzRequest,
    ) -> dict[str, Any]:
        return _refusals_as_400(
            lambda: service.invoke(
                "library.albums.add_to_musicbrainz.prepare", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/missing-albums/report", tags=["library"], dependencies=[secured])
    def library_missing_albums_report(request: MissingAlbumsReportRequest) -> dict[str, Any]:
        """Read-only: the release groups MusicBrainz lists for an artist that the Library lacks
        (submit it as an operation run for Pause, Continue and Cancel)."""

        return _refusals_as_400(
            lambda: service.invoke("library.missing_albums.report", _operation_arguments(request))
        )

    @app.post("/v1/library/albums/why-split", tags=["library"], dependencies=[secured])
    def library_albums_why_split(request: AlbumSplitRequest) -> dict[str, Any]:
        """Read an album's songs and name the players that split it, and why. No player is asked."""
        return _refusals_as_400(
            lambda: service.invoke("library.albums.why_split", _operation_arguments(request))
        )

    @app.post("/v1/library/albums/list", tags=["library"], dependencies=[secured])
    def library_albums_list(request: LibraryAlbumsListRequest) -> dict[str, Any]:
        """Read-only: the Library's albums with their track and cover counts, years, genre,
        formats and cover state, filtered and sorted as the desktop's Albums view lists them."""

        return _refusals_as_400(
            lambda: service.invoke("library.albums.list", _operation_arguments(request))
        )

    # 0.8.21, rulings (dm)-(dr): the genre rules and the genre repair.
    @app.post("/v1/library/paths/check", tags=["library"], dependencies=[secured])
    def library_paths_check(request: LibraryPathsCheckRequest) -> dict[str, Any]:
        """Read-only: every current file whose path a write could not keep (too long, unsafe
        or hidden), with Library health's line and the Shorten names preview to run."""

        return _refusals_as_400(
            lambda: service.invoke("library.paths.check", _operation_arguments(request))
        )

    @app.post("/v1/library/genres/classify", tags=["library"], dependencies=[secured])
    def library_genres_classify(request: GenresClassifyRequest) -> dict[str, Any]:
        """Read-only: each genre value's category and target under the saved genre rules."""

        return _refusals_as_400(
            lambda: service.invoke("library.genres.classify", _operation_arguments(request))
        )

    @app.post("/v1/library/genres/repair/plan", tags=["library"], dependencies=[secured])
    def library_genres_repair_plan(request: GenreRepairPlanRequest) -> dict[str, Any]:
        """Read-only: plan the genre repair (proposed genre, source and evidence per file)."""

        return _refusals_as_400(
            lambda: service.invoke("library.genres.repair.plan", _operation_arguments(request))
        )

    @app.post("/v1/library/genres/styles/review", tags=["library"], dependencies=[secured])
    def library_genres_styles_review(request: DiscogsStyleReviewRequest) -> dict[str, Any]:
        """Look up the styles linked to this track's exact Discogs release."""
        return _refusals_as_400(
            lambda: service.invoke("library.genres.styles.review", _operation_arguments(request))
        )

    @app.post("/v1/library/genres/lastfm/review", tags=["library"], dependencies=[secured])
    def library_genres_lastfm_review(
        request: LastFmGenreReviewRequest, response: Response
    ) -> dict[str, Any]:
        """Look up private Last.fm genre evidence with its source and attribution."""
        response.headers["Cache-Control"] = "no-store"
        return _refusals_as_400(
            lambda: service.invoke("library.genres.lastfm.review", _operation_arguments(request))
        )

    @app.post("/v1/library/genres/repair/preview", tags=["library"], dependencies=[secured])
    def library_genres_repair_preview(request: GenreRepairPreviewRequest) -> dict[str, Any]:
        """Preview: bind a plan's writable rows into a confirmation id (writes no file)."""

        return _refusals_as_400(
            lambda: service.invoke("library.genres.repair.preview", _operation_arguments(request))
        )

    @app.post("/v1/library/evidence-confidence/refresh", tags=["library"], dependencies=[secured])
    def library_evidence_confidence_refresh(
        request: EvidenceConfidenceRefreshRequest,
    ) -> dict[str, Any]:
        """Work out the evidence confidence of the current research candidates (writes the
        database only)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.evidence_confidence.refresh", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/library/evidence-confidence/refit/preview", tags=["library"], dependencies=[secured]
    )
    def library_evidence_confidence_refit_preview() -> dict[str, Any]:
        """Fit a new confidence model on the decided proposals and compare it with the active
        one (stores the waiting preview only; best as an operation run)."""

        return _refusals_as_400(
            lambda: service.invoke("library.evidence_confidence.refit.preview", {})
        )

    @app.post(
        "/v1/library/evidence-confidence/refit/execute", tags=["library"], dependencies=[secured]
    )
    def library_evidence_confidence_refit_execute(
        request: EvidenceRefitExecuteRequest,
    ) -> dict[str, Any]:
        """Apply a previewed refit, on its confirmation id (writes the database only)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.evidence_confidence.refit.execute", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/library/evidence-confidence/refit/undo", tags=["library"], dependencies=[secured]
    )
    def library_evidence_confidence_refit_undo(request: EvidenceRefitUndoRequest) -> dict[str, Any]:
        """Undo an applied refit, on its operation id (writes the database only)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.evidence_confidence.refit.undo", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/accuracy-report/run", tags=["library"], dependencies=[secured])
    def library_accuracy_report_run() -> dict[str, Any]:
        """Measure the confident proposals of the latest decisions and store the report
        (read-only for media; best as an operation run)."""

        return _refusals_as_400(lambda: service.invoke("library.accuracy_report.run", {}))

    @app.get("/v1/library/accuracy-report/latest", tags=["library"], dependencies=[secured])
    def library_accuracy_report_latest() -> dict[str, Any]:
        """The newest accuracy report and its standing refit suggestion."""

        return _refusals_as_400(lambda: service.invoke("library.accuracy_report.latest", {}))

    @app.get("/v1/library/accuracy-report/history", tags=["library"], dependencies=[secured])
    def library_accuracy_report_history(
        limit: Annotated[int, Query(ge=1, le=120)] = 24,
    ) -> dict[str, Any]:
        """Every stored report's confident band, newest first."""

        return _refusals_as_400(
            lambda: service.invoke("library.accuracy_report.history", {"limit": limit})
        )

    @app.post("/v1/library/genres/read", tags=["library"], dependencies=[secured])
    def library_genres_read(request: GenresReadRequest) -> dict[str, Any]:
        """Read every genre of the files whose rows hold their first genre only (writes the
        database only)."""

        return _refusals_as_400(
            lambda: service.invoke("library.genres.read", _operation_arguments(request))
        )

    @app.post("/v1/library/genres/repair/execute", tags=["library"], dependencies=[secured])
    def library_genres_repair_execute(request: GenreRepairExecuteRequest) -> dict[str, Any]:
        """Write the confirmed genres in batches (metadata transaction, backup, Undo)."""

        return _refusals_as_400(
            lambda: service.invoke("library.genres.repair.execute", _operation_arguments(request))
        )

    @app.post("/v1/library/genres/repair/undo", tags=["library"], dependencies=[secured])
    def library_genres_repair_undo(request: GenreRepairUndoRequest) -> dict[str, Any]:
        """Restore one genre repair batch from its verified backups."""

        return _refusals_as_400(
            lambda: service.invoke("library.genres.repair.undo", _operation_arguments(request))
        )

    # 0.8.17: Use the album's main cover on a Mixed covers album's odd tracks.
    @app.post("/v1/library/albums/mixed-covers/plan", tags=["library"], dependencies=[secured])
    def library_albums_mixed_covers_plan(request: MixedCoversPlanRequest) -> dict[str, Any]:
        """Read-only: the main cover, odd tracks and left-out albums of Use the album's main
        cover, from the database alone."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.albums.mixed_covers.plan", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/albums/mixed-covers/preview", tags=["library"], dependencies=[secured])
    def library_albums_mixed_covers_preview(
        request: MixedCoversPreviewRequest,
    ) -> dict[str, Any]:
        """Preview: check the named albums on disk and bind the write (writes nothing)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.albums.mixed_covers.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/albums/mixed-covers/execute", tags=["library"], dependencies=[secured])
    def library_albums_mixed_covers_execute(
        request: MixedCoversExecuteRequest,
    ) -> dict[str, Any]:
        """Write the album's main cover to the confirmed odd tracks (artwork transaction,
        backup, verification, journal; artwork.undo reverses each)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.albums.mixed_covers.execute", _operation_arguments(request)
            )
        )

    # 0.8.4 part C: library statistics snapshots.
    @app.post("/v1/library/statistics/snapshots/list", tags=["library"], dependencies=[secured])
    def library_statistics_snapshots_list(
        request: LibraryStatisticsListRequest,
    ) -> dict[str, Any]:
        """Read-only: the library statistics snapshots in a time range, with selected metrics."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.statistics.snapshots.list", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/statistics/snapshots/get", tags=["library"], dependencies=[secured])
    def library_statistics_snapshots_get(request: LibraryStatisticsGetRequest) -> dict[str, Any]:
        """Read-only: one library statistics snapshot (by id, or the latest), whole."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.statistics.snapshots.get", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/statistics/snapshots/take", tags=["library"], dependencies=[secured])
    def library_statistics_snapshots_take(
        request: LibraryStatisticsTakeRequest,
    ) -> dict[str, Any]:
        """Take a library statistics snapshot now (writes one statistics row; 503 while this
        server cannot write)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.statistics.snapshots.take", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/statistics/trend", tags=["library"], dependencies=[secured])
    def library_statistics_trend(request: LibraryStatisticsTrendRequest) -> dict[str, Any]:
        """Read-only: the latest snapshot compared with the one taken a number of days before."""

        return _refusals_as_400(
            lambda: service.invoke("library.statistics.trend", _operation_arguments(request))
        )

    # 0.8.6: the Analytics figures.
    @app.post("/v1/analytics/metrics", tags=["library"], dependencies=[secured])
    def analytics_metrics(request: AnalyticsMetricsRequest) -> dict[str, Any]:
        """Read-only: the figures of one Analytics tab or of named metrics, filtered."""

        return _refusals_as_400(
            lambda: service.invoke("analytics.metrics", _operation_arguments(request))
        )

    @app.post("/v1/analytics/catalog", tags=["library"], dependencies=[secured])
    def analytics_catalog(request: AnalyticsCatalogRequest) -> dict[str, Any]:
        """Read-only: Analytics tabs with group IDs, metrics and optional filter choices."""

        return _refusals_as_400(
            lambda: service.invoke("analytics.catalog", _operation_arguments(request))
        )

    @app.post("/v1/analytics/tracks", tags=["library"], dependencies=[secured])
    def analytics_tracks(request: AnalyticsTracksRequest) -> dict[str, Any]:
        """Read-only: the tracks one Analytics bar stands for (its facet, or several bars'
        facets, and the filters)."""

        return _refusals_as_400(
            lambda: service.invoke("analytics.tracks", _operation_arguments(request))
        )

    # Genres over time (unreleased): one route per analytics.genres.* figure.
    add_genre_history_routes(app, service, dependencies=[secured], refusals_as_400=_refusals_as_400)
    # 0.8.64: Check for new playlists and Playlists to catch up.
    add_playlist_check_routes(
        app, service, dependencies=[secured], refusals_as_400=_refusals_as_400
    )
    # 0.9.11: the Playlists page.
    add_playlist_arrange_routes(
        app, service, dependencies=[secured], refusals_as_400=_refusals_as_400
    )
    add_playlist_songs_routes(
        app, service, dependencies=[secured], refusals_as_400=_refusals_as_400
    )
    add_playlist_export_routes(
        app, service, dependencies=[secured], refusals_as_400=_refusals_as_400
    )
    add_playlist_nightly_routes(
        app, service, dependencies=[secured], refusals_as_400=_refusals_as_400
    )
    # 0.9.13: a music folder that moved.
    add_moved_folder_routes(app, service, dependencies=[secured], refusals_as_400=_refusals_as_400)
    add_inbox_routes(app, service, dependencies=[secured], refusals_as_400=_refusals_as_400)

    @app.post("/v1/library/manifest/export", tags=["library"], dependencies=[secured])
    def library_manifest_export(request: LibraryManifestExportRequest) -> dict[str, Any]:
        """Write the Library's copy-integrity manifest (size, SHA-256, decoded-audio MD5)."""

        return _refusals_as_400(
            lambda: service.invoke("library.manifest.export", _operation_arguments(request))
        )

    @app.post("/v1/library/manifest/verify", tags=["library"], dependencies=[secured])
    def library_manifest_verify(request: LibraryManifestVerifyRequest) -> dict[str, Any]:
        """Read-only: check a manifest against the Library or a backup copy."""

        return _refusals_as_400(
            lambda: service.invoke("library.manifest.verify", _operation_arguments(request))
        )

    # 0.8.37 part QX: the library integrity audits.
    @app.post("/v1/library/manifest/check", tags=["library"], dependencies=[secured])
    def library_manifest_check(request: LibraryManifestCheckRequest) -> dict[str, Any]:
        """Check the Library against the previous manifest check (writes only its manifest and
        report); status_only returns the schedule and the latest check."""

        return _refusals_as_400(
            lambda: service.invoke("library.manifest.check", _operation_arguments(request))
        )

    @app.post("/v1/library/intake/run", tags=["library"], dependencies=[secured])
    def library_intake_run(folder: str | None = None) -> dict[str, Any]:
        """Check the Inbox under each folder's current permission."""
        return _refusals_as_400(
            lambda: service.invoke(
                "library.intake.run", {} if folder is None else {"folder": folder}
            )
        )

    @app.get("/v1/library/intake/list", tags=["library"], dependencies=[secured])
    def library_intake_list(limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Read stored intake comparisons."""
        return _refusals_as_400(
            lambda: service.invoke("library.intake.list", {"limit": limit, "offset": offset})
        )

    @app.post("/v1/library/backup-compare/audit", tags=["library"], dependencies=[secured])
    def library_backup_compare_audit(request: BackupCompareAuditRequest) -> dict[str, Any]:
        """Read-only: compare the Library with its backup copies and classify each missing,
        changed or emptied file."""

        return _refusals_as_400(
            lambda: service.invoke("library.backup_compare.audit", _operation_arguments(request))
        )

    @app.post("/v1/library/genres/loss-audit", tags=["library"], dependencies=[secured])
    def library_genres_loss_audit(request: GenreLossAuditRequest) -> dict[str, Any]:
        """Read-only: the files an older non-ID3 write took genres from."""

        return _refusals_as_400(
            lambda: service.invoke("library.genres.loss_audit", _operation_arguments(request))
        )

    # 0.7.63: duplicate Plex artist items merged into one.
    @app.post("/v1/plex/artists/merge/preview", tags=["plex"], dependencies=[secured])
    def plex_artists_merge_preview(request: PlexArtistMergePreviewRequest) -> dict[str, Any]:
        """Read the named items' artists' Plex items again and plan each merge.

        Each group reports canonical_source: without an artist-name spelling, the only agent-matched
        item's title is the canonical one (agent_matched_item), with the setting
        plex_artist_merge_agent_match_canonical (default on). Two or more agent-matched spellings
        follow plex_artist_merge_multi_match_spelling (musicbrainz, default: musicbrainz_name;
        most_tracks; review); a group left for review reports spelling_review.
        """

        return _refusals_as_400(lambda: service.preview_plex_artist_merge(request.rating_keys))

    @app.post("/v1/plex/artists/merge/execute", tags=["plex"], dependencies=[secured])
    def plex_artists_merge_execute(request: PlexArtistMergeRequest) -> dict[str, Any]:
        """Re-plan, refuse on change, journal, merge and verify (not undoable by the tool)."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        confirmation_id = request.confirmation_id
        return _refusals_as_400(
            lambda: service.execute_plex_artist_merge(
                request.rating_keys, confirmation_id=confirmation_id
            )
        )

    # 0.7.85: Plex's Various Artists items merged into one.
    @app.post("/v1/plex/artists/various/consolidate/preview", tags=["plex"], dependencies=[secured])
    def plex_artists_various_consolidate_preview(
        request: PlexVariousArtistsPreviewRequest,
    ) -> dict[str, Any]:
        """Plan merging every Various Artists item (any language, or MusicBrainz's Various
        Artists) into one primary titled Various Artists; read-only."""

        del request
        return _refusals_as_400(service.preview_plex_various_artists)

    @app.post("/v1/plex/artists/various/consolidate/execute", tags=["plex"], dependencies=[secured])
    def plex_artists_various_consolidate_execute(
        request: PlexVariousArtistsRequest,
    ) -> dict[str, Any]:
        """Re-plan, refuse on change, journal, merge, verify and set the title Various Artists
        (not undoable by the tool)."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        confirmation_id = request.confirmation_id
        return _refusals_as_400(
            lambda: service.execute_plex_various_artists(confirmation_id=confirmation_id)
        )

    # 0.7.46: one exact spelling per artist identity.
    @app.post("/v1/library/artist-names/audit", tags=["library"], dependencies=[secured])
    def artist_names_audit(request: ArtistNameAuditRequest) -> dict[str, Any]:
        """Read-only: artist identities, canonical spellings, variants and Plex artist items."""

        return service.audit_artist_names(
            classes=request.classes,
            query=request.query,
            identity_ids=request.identity_ids,
            limit=request.limit,
            offset=request.offset,
            report=request.report,
            refresh=request.refresh,
        )

    @app.get("/v1/library/artist-names/overrides", tags=["library"], dependencies=[secured])
    def artist_names_overrides() -> dict[str, Any]:
        """Read-only: the user's canonical artist spellings."""

        return service.artist_name_overrides()

    @app.post("/v1/library/artist-names/overrides", tags=["library"], dependencies=[secured])
    def artist_names_override_set(request: ArtistNameOverrideRequest) -> dict[str, Any]:
        """Choose one identity's canonical spelling (journaled; no media is written)."""

        return service.set_artist_name_override(
            request.canonical, identity_id=request.identity_id, note=request.note
        )

    @app.post("/v1/library/artist-names/overrides/remove", tags=["library"], dependencies=[secured])
    def artist_names_override_remove(request: ArtistNameOverrideRemoveRequest) -> dict[str, Any]:
        """Remove one override (journaled)."""

        return service.remove_artist_name_override(request.identity_id)

    @app.post("/v1/library/artist-names/authority", tags=["library"], dependencies=[secured])
    def artist_names_authority(request: ArtistNameAuthorityRequest) -> dict[str, Any]:
        """Read-only: every recorded canonical spelling."""

        return service.artist_name_authority(limit=request.limit, offset=request.offset)

    @app.post("/v1/library/artist-names/unify/preview", tags=["library"], dependencies=[secured])
    def artist_names_unify_preview(request: ArtistNameUnifyPreviewRequest) -> dict[str, Any]:
        """Plan 1-256 files (paths or identities) into a confirmation id."""

        return _refusals_as_400(
            lambda: service.preview_artist_name_unify(
                paths=None if request.paths is None else [Path(item) for item in request.paths],
                identity_ids=request.identity_ids,
                classes=request.classes,
                synchronize_plex=request.synchronize_plex,
                merge_plex_artists=request.merge_plex_artists,
                merge_album_splits=request.merge_album_splits,
            )
        )

    @app.post("/v1/library/artist-names/unify/execute", tags=["library"], dependencies=[secured])
    def artist_names_unify_execute(request: ArtistNameUnifyRequest) -> dict[str, Any]:
        """Write an unchanged preview, record the spellings, sync Plex and merge artists."""

        confirmation_id = request.confirmation_id
        if confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        # 0.7.48: a file that fails to write is a structured result (status partial or
        # failed with failed_files), not an error; a refusal is a 400.
        return _refusals_as_400(
            lambda: service.execute_artist_name_unify(
                confirmation_id=confirmation_id,
                paths=None if request.paths is None else [Path(item) for item in request.paths],
                identity_ids=request.identity_ids,
                classes=request.classes,
                synchronize_plex=request.synchronize_plex,
                merge_plex_artists=request.merge_plex_artists,
                merge_album_splits=request.merge_album_splits,
            )
        )

    @app.post("/v1/library/artist-names/unify/undo", tags=["library"], dependencies=[secured])
    def artist_names_unify_undo(request: ArtistNameUndoRequest) -> dict[str, Any]:
        """Restore one unification's files from their backups."""

        return _refusals_as_400(
            lambda: service.undo_artist_name_unify(
                request.operation_id, synchronize_plex=request.synchronize_plex
            )
        )

    @app.post("/v1/library/artist-names/journal", tags=["library"], dependencies=[secured])
    def artist_names_journal(request: ArtistNameJournalRequest) -> dict[str, Any]:
        """Read-only: unifications, Undo, Plex artist merges and override changes."""

        return service.artist_name_journal(limit=request.limit, kinds=request.kinds)

    # 0.7.50: the MusicBrainz release identity of written files.
    @app.post("/v1/library/release-ids/audit", tags=["library"], dependencies=[secured])
    def release_ids_audit(request: ReleaseIdAuditRequest) -> dict[str, Any]:
        """Read-only: written files whose MusicBrainz identifiers disagree with their album."""

        return _refusals_as_400(
            lambda: service.audit_release_ids(
                paths=None if request.paths is None else [Path(item) for item in request.paths],
                folder=None if request.folder is None else Path(request.folder),
                statuses=request.statuses,
                limit=request.limit,
                offset=request.offset,
                report=request.report,
            )
        )

    @app.post("/v1/library/release-ids/repair/preview", tags=["library"], dependencies=[secured])
    def release_ids_repair_preview(request: ReleaseIdRepairPreviewRequest) -> dict[str, Any]:
        """Plan 1-256 written files' identifier repair into a confirmation id (read-only)."""

        return _refusals_as_400(
            lambda: service.preview_release_id_repair(
                paths=[Path(item) for item in request.paths],
                include_unverified=request.include_unverified,
                check_plex_albums=request.check_plex_albums,
            )
        )

    @app.post("/v1/library/release-ids/repair/execute", tags=["library"], dependencies=[secured])
    def release_ids_repair_execute(request: ReleaseIdRepairRequest) -> dict[str, Any]:
        """Write an unchanged preview's identifiers through the metadata transaction."""

        confirmation_id = request.confirmation_id
        if confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        # A file that fails to write is a structured result (status partial or failed with
        # failed_files), not an error; a refusal is a 400.
        return _refusals_as_400(
            lambda: service.execute_release_id_repair(
                confirmation_id=confirmation_id,
                paths=[Path(item) for item in request.paths],
                include_unverified=request.include_unverified,
                check_plex_albums=request.check_plex_albums,
            )
        )

    @app.post("/v1/library/release-ids/repair/undo", tags=["library"], dependencies=[secured])
    def release_ids_repair_undo(request: ReleaseIdUndoRequest) -> dict[str, Any]:
        """Restore one repair's files from their verified backups."""

        return _refusals_as_400(lambda: service.undo_release_id_repair(request.operation_id))

    # 0.8.13 (part X): the identification state of records a write reset.
    @app.post("/v1/library/identification/repair/preview", tags=["library"], dependencies=[secured])
    def identification_repair_preview(
        request: IdentificationRepairPreviewRequest,
    ) -> dict[str, Any]:
        """Read-only: derive reset identification states from durable evidence."""

        return _refusals_as_400(
            lambda: service.preview_identification_repair(
                paths=None if request.paths is None else [Path(item) for item in request.paths],
                reasons=None if request.reasons is None else list(request.reasons),
                item_limit=request.item_limit,
            )
        )

    @app.post("/v1/library/identification/repair/execute", tags=["library"], dependencies=[secured])
    def identification_repair_execute(request: IdentificationRepairRequest) -> dict[str, Any]:
        """Set an unchanged preview's identification states (database only)."""

        return _refusals_as_400(
            lambda: service.execute_identification_repair(
                confirmation_id=request.confirmation_id,
                paths=None if request.paths is None else [Path(item) for item in request.paths],
                reasons=None if request.reasons is None else list(request.reasons),
            )
        )

    # 0.7.54: credits earlier writes dropped or collapsed.
    @app.post("/v1/library/credits/audit", tags=["library"], dependencies=[secured])
    def credits_audit(request: CreditsAuditRequest) -> dict[str, Any]:
        """Read-only: written files whose credits evidence proves changed (page or report)."""

        return _refusals_as_400(
            lambda: service.audit_credits(
                paths=None if request.paths is None else [Path(path) for path in request.paths],
                statuses=request.statuses,
                limit=request.limit,
                offset=request.offset,
                report=request.report,
            )
        )

    @app.post("/v1/library/credits/repair/preview", tags=["library"], dependencies=[secured])
    def credits_repair_preview(request: CreditsRepairPreviewRequest) -> dict[str, Any]:
        """Plan the files' lost credits and bind the plan into a confirmation id."""

        return _refusals_as_400(
            lambda: service.preview_credits_repair(paths=[Path(path) for path in request.paths])
        )

    @app.post("/v1/library/credits/repair/execute", tags=["library"], dependencies=[secured])
    def credits_repair_execute(request: CreditsRepairRequest) -> dict[str, Any]:
        """Write an unchanged preview's credits back through the metadata transaction."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        confirmation_id = request.confirmation_id
        return _refusals_as_400(
            lambda: service.execute_credits_repair(
                confirmation_id=confirmation_id, paths=[Path(path) for path in request.paths]
            )
        )

    @app.post("/v1/library/credits/repair/undo", tags=["library"], dependencies=[secured])
    def credits_repair_undo(request: CreditsUndoRequest) -> dict[str, Any]:
        """Restore one credits repair's files from their verified backups."""

        return _refusals_as_400(lambda: service.undo_credits_repair(request.operation_id))

    # 0.7.95 (ruling cl): written albums' stale compilation frames.
    @app.post("/v1/library/stale-frames/audit", tags=["library"], dependencies=[secured])
    def stale_frames_audit(request: StaleFramesAuditRequest) -> dict[str, Any]:
        """Read-only: written albums' files with stale original-date, compilation or VA sort
        frames."""

        return _refusals_as_400(
            lambda: service.audit_stale_frames(
                paths=None if request.paths is None else [Path(path) for path in request.paths],
                statuses=request.statuses,
                limit=request.limit,
                offset=request.offset,
            )
        )

    # 0.7.96: track totals larger than the album.
    @app.post("/v1/library/track-totals/audit", tags=["library"], dependencies=[secured])
    def track_totals_audit(request: TrackTotalsAuditRequest) -> dict[str, Any]:
        """Read-only: files whose track total or number exceeds their album's track count."""

        return _refusals_as_400(
            lambda: service.audit_track_totals(
                paths=None if request.paths is None else [Path(path) for path in request.paths],
                limit=request.limit,
                offset=request.offset,
            )
        )

    # 0.7.97 part A: ruling (dh), repeated titles inside one album or show.
    @app.post("/v1/library/title-repeats/audit", tags=["library"], dependencies=[secured])
    def title_repeats_audit(request: TitleRepeatsAuditRequest) -> dict[str, Any]:
        """Read-only: albums and shows whose song titles repeat, and the numbered titles."""

        return _refusals_as_400(
            lambda: service.audit_title_repeats(
                paths=None if request.paths is None else [Path(path) for path in request.paths],
                limit=request.limit,
                offset=request.offset,
            )
        )

    # 0.7.96 part B: the batch rewrite of stale (cl) frames.
    @app.post("/v1/library/stale-frames/rewrite/preview", tags=["library"], dependencies=[secured])
    def stale_frames_rewrite_preview(request: StaleFramesRewritePreviewRequest) -> dict[str, Any]:
        """Read-only: bind the stale files and their values for the album-frames rewrite."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.stale_frames.rewrite.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/stale-frames/rewrite/execute", tags=["library"], dependencies=[secured])
    def stale_frames_rewrite_execute(request: StaleFramesRewriteExecuteRequest) -> dict[str, Any]:
        """Rewrite the previewed files so only their stale album frames change; Plex
        refreshed."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.stale_frames.rewrite.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/stale-frames/rewrite/undo", tags=["library"], dependencies=[secured])
    def stale_frames_rewrite_undo(request: StaleFramesRewriteUndoRequest) -> dict[str, Any]:
        """Undo stale-frames rewrites in bulk (review.undo of each operation)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.stale_frames.rewrite.undo", _operation_arguments(request)
            )
        )

    # 0.7.96 part B: non-music content (rulings cn-cu).
    @app.post("/v1/library/content-classes/audit", tags=["library"], dependencies=[secured])
    def content_classes_audit(request: ContentClassesAuditRequest) -> dict[str, Any]:
        """Read-only: each file's content class, reasons, source and title
        (content_class_detection)."""

        return _refusals_as_400(
            lambda: service.audit_content_classes(
                paths=None if request.paths is None else [Path(path) for path in request.paths],
                folders=(
                    None if request.folders is None else [Path(path) for path in request.folders]
                ),
                classes=request.classes,
                include_music=request.include_music,
                limit=request.limit,
                offset=request.offset,
                signal_limit=request.signal_limit,
                transcribe=request.transcribe,
            )
        )

    # 0.7.97 part B: the optional speech add-on on this computer.
    @app.get("/v1/library/content-speech/status", tags=["library"], dependencies=[secured])
    def content_speech_status() -> dict[str, Any]:
        """Read-only: whether the speech add-on (the pyproject extra speech) is installed, its
        model cached and the machine-local settings enable it; the next step."""

        return service.content_speech_status()

    @app.post("/v1/library/content-classes/groupings", tags=["library"], dependencies=[secured])
    def content_classes_groupings(request: ContentClassesGroupingsRequest) -> dict[str, Any]:
        """Read-only: the values rows the non-music content rules give non-music content."""

        return _refusals_as_400(
            lambda: service.content_class_groupings(
                paths=None if request.paths is None else [Path(path) for path in request.paths],
                rows=request.rows,
                source_years=request.source_years,
                lookup_source_years=request.lookup_source_years,
                signal_limit=request.signal_limit,
            )
        )

    # 0.7.57: comment frames earlier writes copied from the ID3v1 trailer.
    @app.post("/v1/library/comment-frames/audit", tags=["library"], dependencies=[secured])
    def comment_frames_audit(request: CommentFramesAuditRequest) -> dict[str, Any]:
        """Read-only: written files holding a frame copied from the ID3v1 comment."""

        return _refusals_as_400(
            lambda: service.audit_comment_frames(
                paths=None if request.paths is None else [Path(path) for path in request.paths],
                statuses=request.statuses,
                limit=request.limit,
                offset=request.offset,
                report=request.report,
            )
        )

    @app.post("/v1/library/comment-frames/repair/preview", tags=["library"], dependencies=[secured])
    def comment_frames_repair_preview(request: CommentFramesRepairPreviewRequest) -> dict[str, Any]:
        """Plan removing the files' copied frames and bind the plan into a confirmation id."""

        return _refusals_as_400(
            lambda: service.preview_comment_frames_repair(
                paths=[Path(path) for path in request.paths]
            )
        )

    @app.post("/v1/library/comment-frames/repair/execute", tags=["library"], dependencies=[secured])
    def comment_frames_repair_execute(request: CommentFramesRepairRequest) -> dict[str, Any]:
        """Remove an unchanged preview's copied frames through the metadata transaction."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        confirmation_id = request.confirmation_id
        return _refusals_as_400(
            lambda: service.execute_comment_frames_repair(
                confirmation_id=confirmation_id, paths=[Path(path) for path in request.paths]
            )
        )

    @app.post("/v1/library/comment-frames/repair/undo", tags=["library"], dependencies=[secured])
    def comment_frames_repair_undo(request: CommentFramesUndoRequest) -> dict[str, Any]:
        """Restore one comment-frame repair's files from their verified backups."""

        return _refusals_as_400(lambda: service.undo_comment_frames_repair(request.operation_id))

    # 0.7.61: duplicate copies of one recording.
    @app.post("/v1/library/duplicates/audit", tags=["library"], dependencies=[secured])
    def duplicate_copies_audit(request: DuplicateCopiesAuditRequest) -> dict[str, Any]:
        """Read-only: proven copies of one recording, the kept copy and why (whole albums are
        kept together, setting Retain full albums: duplicate_copies_keep_whole_albums;
        album_units, kept_paths, kept_because / removed_because), other versions.
        Filtered saved results add matching_groups to each summary.patterns entry alongside
        whole groups and removable_groups. matching_skipped counts skipped groups within
        the selected pattern and filters before paging."""

        return _refusals_as_400(
            lambda: service.audit_duplicate_copies(
                paths=None if request.paths is None else [Path(path) for path in request.paths],
                statuses=request.statuses,
                limit=request.limit,
                offset=request.offset,
                report=request.report,
                patterns=request.patterns,
                pattern=request.pattern,
                search=request.search,
                subsets=request.subsets,
                skipped_groups=request.skipped_groups,
                from_checkpoint=request.from_checkpoint,
                max_groups=request.max_groups,
                control=request.control,
            )
        )

    @app.post("/v1/library/duplicates/plex-facts/refresh", tags=["library"], dependencies=[secured])
    def duplicate_plex_facts_refresh(request: DuplicatePlexFactsRefreshRequest) -> dict[str, Any]:
        """Queue a read of Plex observations for the saved comparison."""
        return service.invoke(
            "library.duplicates.plex_facts.refresh", {"comparison_id": request.comparison_id}
        )

    @app.post("/v1/library/duplicates/waveforms", tags=["library"], dependencies=[secured])
    def duplicate_waveforms(request: DuplicateWaveformsRequest) -> dict[str, Any]:
        """Read bounded peak samples from the current Library copies."""

        return _refusals_as_400(
            lambda: service.duplicate_waveforms(paths=[Path(path) for path in request.paths])
        )

    @app.get("/v1/library/duplicates/exclusions/list", tags=["library"], dependencies=[secured])
    def duplicate_exclusions_list(limit: int = 50, offset: int = 0) -> dict[str, Any]:
        """List the saved pairs of exact Library copies."""

        return _refusals_as_400(lambda: service.duplicate_exclusions(limit=limit, offset=offset))

    @app.post(
        "/v1/library/duplicates/exclusions/remember", tags=["library"], dependencies=[secured]
    )
    def duplicate_exclusions_remember(
        request: DuplicateExclusionsRememberRequest,
    ) -> dict[str, Any]:
        """Keep selected copies apart in one group of 2 to 30 files."""

        return _refusals_as_400(
            lambda: service.remember_duplicate_exclusion(
                paths=[Path(path) for path in request.paths],
                kept_paths=None
                if request.kept_paths is None
                else [Path(path) for path in request.kept_paths],
            )
        )

    @app.post("/v1/library/duplicates/exclusions/forget", tags=["library"], dependencies=[secured])
    def duplicate_exclusions_forget(request: DuplicateExclusionsForgetRequest) -> dict[str, Any]:
        """Forget one saved Not duplicates decision."""

        return _refusals_as_400(
            lambda: service.forget_duplicate_exclusion(exclusion_id=request.exclusion_id)
        )

    @app.post("/v1/library/duplicates/remove/preview", tags=["library"], dependencies=[secured])
    def duplicate_copies_remove_preview(
        request: DuplicateCopiesRemovePreviewRequest,
    ) -> dict[str, Any]:
        """Plan removing the named groups' other copies; returns the confirmation id.

        A compilation album's carry is held back (carry_held_compilation; carries_held_compilation,
        carries_held_compilation_count).
        The preview lists exact lyrics and images to move with their audio.
        """

        return _refusals_as_400(
            lambda: service.preview_duplicate_copies_removal(
                paths=[Path(path) for path in request.paths],
                group_ids=request.group_ids,
                synchronize_plex=request.synchronize_plex,
                keep=_keep_paths(request.keep),
                allow_other_albums=request.allow_other_albums,
                remove_own_copies=[Path(path) for path in request.remove_own_copies],
                kept_paths=[Path(path) for path in request.kept_paths or ()],
                playlist_removal_choice=request.playlist_removal_choice,
            )
        )

    @app.post("/v1/library/duplicates/remove/execute", tags=["library"], dependencies=[secured])
    def duplicate_copies_remove_execute(request: DuplicateCopiesRemoveRequest) -> dict[str, Any]:
        """Carry metadata, move the other copies to recoverable storage, synchronize Plex.

        A carry held back as a compilation album is not written (carries_held_compilation_count).
        The result lists companion_completed and companion_failed by exact path.
        """

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        confirmation_id = request.confirmation_id
        return _refusals_as_400(
            lambda: service.execute_duplicate_copies_removal(
                paths=[Path(path) for path in request.paths],
                confirmation_id=confirmation_id,
                playlist_exception_confirmation_id=request.playlist_exception_confirmation_id,
                group_ids=request.group_ids,
                synchronize_plex=request.synchronize_plex,
                keep=_keep_paths(request.keep),
                allow_other_albums=request.allow_other_albums,
                remove_own_copies=[Path(path) for path in request.remove_own_copies],
                kept_paths=[Path(path) for path in request.kept_paths or ()],
                playlist_removal_choice=request.playlist_removal_choice,
            )
        )

    @app.post("/v1/library/duplicates/restore", tags=["library"], dependencies=[secured])
    def duplicate_copies_restore(request: DuplicateCopiesRestoreRequest) -> dict[str, Any]:
        """Restore one removal run's managed-recovery copies and undo its metadata carries."""

        return _refusals_as_400(
            lambda: service.restore_duplicate_copies(
                request.run_id, undo_metadata_carry=request.undo_metadata_carry
            )
        )

    # 0.7.98 part A: removed copies' user data restored from a Plex database backup.
    @app.post("/v1/library/duplicates/user-data/audit", tags=["library"], dependencies=[secured])
    def library_duplicates_user_data_audit(
        request: DuplicateUserDataAuditRequest,
    ) -> dict[str, Any]:
        """Read-only: the ratings, plays, tags and rating frames past duplicate removals lost,
        from a Plex database backup, per removed copy with what the retained copy would get."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.user_data.audit", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/library/duplicates/user-data/restore/preview",
        tags=["library"],
        dependencies=[secured],
    )
    def library_duplicates_user_data_restore_preview(
        request: DuplicateUserDataRestorePreviewRequest,
    ) -> dict[str, Any]:
        """Bind every retained copy's restore into a confirmation id (read-only)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.user_data.restore.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/library/duplicates/user-data/restore/execute",
        tags=["library"],
        dependencies=[secured],
    )
    def library_duplicates_user_data_restore_execute(
        request: DuplicateUserDataRestoreRequest,
    ) -> dict[str, Any]:
        """Restore the lost user data to the retained copies (journaled; undo with the
        result's operation_id)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.user_data.restore.execute", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/library/duplicates/user-data/restore/undo",
        tags=["library"],
        dependencies=[secured],
    )
    def library_duplicates_user_data_restore_undo(
        request: DuplicateUserDataUndoRequest,
    ) -> dict[str, Any]:
        """Undo one user-data restore run (its operation_id)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.user_data.restore.undo", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/duplicates/user-data/journal", tags=["library"], dependencies=[secured])
    def library_duplicates_user_data_journal(
        request: DuplicateUserDataJournalRequest,
    ) -> dict[str, Any]:
        """Read-only: the user-data carries of removals and restores."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.user_data.journal", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/duplicates/reaudit/preview", tags=["library"], dependencies=[secured])
    def duplicates_reaudit_preview(request: DuplicatesReauditPreviewRequest) -> dict[str, Any]:
        """Read-only: past duplicate-removal groups ranked again with today's quality model; the
        groups where a removed copy would now be kept, with a confirmation_id.
        Follow kept tracks through later renames and removals with matching identities.
        Historical whole albums that reach one current album are judged together.
        With approved true, group_keys selects a subset of approved swaps."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.reaudit.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/duplicates/reaudit/execute", tags=["library"], dependencies=[secured])
    def duplicates_reaudit_execute(request: DuplicatesReauditRequest) -> dict[str, Any]:
        """Restore the removed copies that now win and remove the copies kept then in their favour
        through the duplicates removal. With approved true, recheck the swap approvals
        under either re-audit mode."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.reaudit.execute", _operation_arguments(request)
            )
        )

    # 0.8.36 part DQ: the reviewed list of the re-audit's swap proposals.
    @app.post("/v1/library/duplicates/reaudit/propose", tags=["library"], dependencies=[secured])
    def duplicates_reaudit_propose(request: DuplicatesReauditProposeRequest) -> dict[str, Any]:
        """Re-audit past removals and record each proposed swap for review in the database.
        There are no file changes.
        Follow kept tracks through later renames and removals with matching identities.
        Historical whole albums that reach one current album are judged together."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.reaudit.propose", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/duplicates/reaudit/proposals", tags=["library"], dependencies=[secured])
    def duplicates_reaudit_proposals(
        request: DuplicatesReauditProposalsRequest,
    ) -> dict[str, Any]:
        """Read-only: the swap proposals with their kept and recycled copies, their quality, the
        planned repairs and their decisions."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.reaudit.proposals", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/duplicates/reaudit/decide", tags=["library"], dependencies=[secured])
    def duplicates_reaudit_decide(request: DuplicatesReauditDecideRequest) -> dict[str, Any]:
        """Approve, reject or reopen swap proposals (database only; no file changes)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.reaudit.decide", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/duplicates/albums/audit", tags=["library"], dependencies=[secured])
    def duplicate_albums_audit(request: DuplicateAlbumsAuditRequest) -> dict[str, Any]:
        """Read-only: the whole albums past duplicates removals broke, with each removed copy's
        restore operation and the copy it was removed for (loose or in a whole album); an album
        removed whole for a kept whole album is status removed_whole, not broken. Each position is
        judged by its latest removal; an earlier removal a later one superseded (restored, then
        removed again) is flagged superseded and not counted."""

        return _refusals_as_400(
            lambda: service.audit_duplicate_album_breaks(
                run_ids=request.run_ids,
                limit=request.limit,
                offset=request.offset,
                report=request.report,
            )
        )

    # 0.7.82 part B: the built-in Plex check.
    @app.post("/v1/plex/check", tags=["plex"], dependencies=[secured])
    def plex_check(request: PlexCheckRequest) -> dict[str, Any]:
        """Read-only: find written files in Plex by exact path (new rating keys after renames,
        multi-part items), compare tags, album and poster; synchronized, different, not_in_plex,
        misfiled (a Various Artists original by decision is correct under Various Artists) or
        album_split."""

        return _refusals_as_400(lambda: service.invoke("plex.check", _operation_arguments(request)))

    @app.post("/v1/plex/check/resync/preview", tags=["plex"], dependencies=[secured])
    def plex_check_resync_preview(request: PlexCheckResyncPreviewRequest) -> dict[str, Any]:
        """Check the files and bind the paced re-sync of the chosen statuses (read-only)."""

        return _refusals_as_400(
            lambda: service.invoke("plex.check.resync.preview", _operation_arguments(request))
        )

    @app.post("/v1/plex/check/resync/execute", tags=["plex"], dependencies=[secured])
    def plex_check_resync_execute(request: PlexCheckResyncRequest) -> dict[str, Any]:
        """Re-synchronize the confirmed files through plex.sync in paced batches of whole
        folders, then check them again."""

        return _refusals_as_400(
            lambda: service.invoke("plex.check.resync.execute", _operation_arguments(request))
        )

    # 0.7.96 part B: Plex regrouping after tag writes.
    @app.post("/v1/plex/regroup/preview", tags=["plex"], dependencies=[secured])
    def plex_regroup_preview(request: PlexRegroupPreviewRequest) -> dict[str, Any]:
        """Plan the regroup of tracks Plex keeps in containers that disagree with their
        tags."""

        return _refusals_as_400(
            lambda: service.invoke("plex.regroup.preview", _operation_arguments(request))
        )

    @app.post("/v1/plex/regroup/execute", tags=["plex"], dependencies=[secured])
    def plex_regroup_execute(request: PlexRegroupExecuteRequest) -> dict[str, Any]:
        """Merge each ready album's containers into its target; journaled and verified."""

        return _refusals_as_400(
            lambda: service.invoke("plex.regroup.execute", _operation_arguments(request))
        )

    @app.post("/v1/plex/post-scan-sweep/preview", tags=["plex"], dependencies=[secured])
    def plex_post_scan_sweep_preview(request: PlexPostScanSweepPreviewRequest) -> dict[str, Any]:
        """Read-only: the tracks Plex created since the last sweep and what the sweep repairs."""

        return _refusals_as_400(
            lambda: service.invoke("plex.post_scan_sweep.preview", _operation_arguments(request))
        )

    @app.post("/v1/plex/post-scan-sweep/execute", tags=["plex"], dependencies=[secured])
    def plex_post_scan_sweep_execute(request: PlexPostScanSweepExecuteRequest) -> dict[str, Any]:
        """Run the post-scan sweep: repair (plex_post_scan_sweep = automatic) or report."""

        return _refusals_as_400(
            lambda: service.invoke("plex.post_scan_sweep.execute", _operation_arguments(request))
        )

    @app.post("/v1/plex/regroup/journal", tags=["plex"], dependencies=[secured])
    def plex_regroup_journal(request: PlexRegroupJournalRequest) -> dict[str, Any]:
        """Read-only: the Plex regroup journal."""

        return _refusals_as_400(
            lambda: service.invoke("plex.regroup.journal", _operation_arguments(request))
        )

    @app.post("/v1/plex/regroup/undo", tags=["plex"], dependencies=[secured])
    def plex_regroup_undo(request: PlexRegroupUndoRequest) -> dict[str, Any]:
        """Undo a regroup or a run of them (tracks back into containers named as before)."""

        return _refusals_as_400(
            lambda: service.invoke("plex.regroup.undo", _operation_arguments(request))
        )

    @app.post("/v1/plex/check/folder", tags=["plex"], dependencies=[secured])
    def plex_check_folder(request: PlexCheckFolderRequest) -> dict[str, Any]:
        """Read-only: what the tool sees of folders whose tracks Plex does not list, and what to
        try (a targeted scan of the exact folder, a forced refresh, the scanner log ...)."""

        return _refusals_as_400(
            lambda: service.invoke("plex.check.folder", _operation_arguments(request))
        )

    @app.post("/v1/plex/misfiled/audit", tags=["plex"], dependencies=[secured])
    def plex_misfiled_audit(request: PlexMisfiledAuditRequest) -> dict[str, Any]:
        """Read-only: files Plex lists under an artist their tags do not name (named artists,
        artists added since a time, or the whole library)."""

        return _refusals_as_400(
            lambda: service.invoke("plex.misfiled.audit", _operation_arguments(request))
        )

    # 0.7.89: Various Artists albums Plex split under their track artists.
    @app.post("/v1/plex/various-artists-splits/audit", tags=["plex"], dependencies=[secured])
    def plex_various_artists_splits_audit(
        request: PlexVariousArtistsSplitsAuditRequest,
    ) -> dict[str, Any]:
        """Read-only: every Plex track once against the Library's tags; Various Artists
        albums' tracks Plex files under another artist, by folder album and title."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.various_artists_splits.audit", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/plex/various-artists-splits/repair/preview", tags=["plex"], dependencies=[secured]
    )
    def plex_various_artists_splits_repair_preview(
        request: PlexVariousArtistsSplitsRepairPreviewRequest,
    ) -> dict[str, Any]:
        """Select the splits to repair (all, folders, or a pilot of whole folder albums up to
        limit tracks) and bind them into a confirmation id (read-only)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.various_artists_splits.repair.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/plex/various-artists-splits/repair/execute", tags=["plex"], dependencies=[secured]
    )
    def plex_various_artists_splits_repair_execute(
        request: PlexVariousArtistsSplitsRepairRequest,
    ) -> dict[str, Any]:
        """Re-synchronize the confirmed splits through plex.sync batch by batch of whole
        folders, journaled per track, then check them again."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.various_artists_splits.repair.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/plex/various-artists-splits/journal", tags=["plex"], dependencies=[secured])
    def plex_various_artists_splits_journal(
        request: PlexVariousArtistsSplitsJournalRequest,
    ) -> dict[str, Any]:
        """Read-only: the Various Artists split repair runs and their tracks."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.various_artists_splits.journal", _operation_arguments(request)
            )
        )

    # 0.7.82 part B: tool-planned batches.
    @app.post(
        "/v1/library/duplicates/remove/batches/preview", tags=["library"], dependencies=[secured]
    )
    def duplicate_copies_batches_preview(
        request: DuplicateCopiesBatchesPreviewRequest,
    ) -> dict[str, Any]:
        """Plan the album-aware removal of any number of files in batches that never split an
        album; each batch previewed and bound into the plan's confirmation (read-only)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.remove.batches.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/library/duplicates/remove/batches/execute", tags=["library"], dependencies=[secured]
    )
    def duplicate_copies_batches_execute(request: DuplicateCopiesBatchesRequest) -> dict[str, Any]:
        """Run a confirmed duplicates plan batch by batch; a changed batch is skipped."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.duplicates.remove.batches.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/full-auto/batches/preview", tags=["library"], dependencies=[secured])
    def full_auto_batches_preview(request: FullAutoBatchesPreviewRequest) -> dict[str, Any]:
        """Plan Full Auto for any number of files in batches that never split an album or one
        recording's copies. Review companion_moves and cue_sheet_holds in each batch."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.full_auto.batches.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/full-auto/batches/execute", tags=["library"], dependencies=[secured])
    def full_auto_batches_execute(request: FullAutoBatchesRequest) -> dict[str, Any]:
        """Skip changed batches. Get a new preview for songs reported in companion_review."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.full_auto.batches.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/recovery/restore/preview", tags=["library"], dependencies=[secured])
    def recovery_restore_preview(request: RecoveryRestorePreviewRequest) -> dict[str, Any]:
        """Plan the bulk restore of removal runs or single removals (read-only)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.recovery.restore.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/recovery/restore/execute", tags=["library"], dependencies=[secured])
    def recovery_restore_execute(request: RecoveryRestoreRequest) -> dict[str, Any]:
        """Restore a confirmed plan's removals in batches, undo their carries, sync Plex."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.recovery.restore.execute", _operation_arguments(request)
            )
        )

    # 0.9.10: the Undo of a restore.
    @app.post("/v1/library/recovery/restore/undo/preview", tags=["library"], dependencies=[secured])
    def recovery_restore_undo_preview(
        request: RecoveryRestoreUndoPreviewRequest,
    ) -> dict[str, Any]:
        """Plan the Undo of one restore: what goes back, what stays and why (read-only)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.recovery.restore.undo.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/library/recovery/restore/undo/execute", tags=["library"], dependencies=[secured])
    def recovery_restore_undo_execute(request: RecoveryRestoreUndoRequest) -> dict[str, Any]:
        """Undo a confirmed restore: songs, playlists, ratings and Plex as they were before."""

        return _refusals_as_400(
            lambda: service.invoke(
                "library.recovery.restore.undo.execute", _operation_arguments(request)
            )
        )

    # 0.7.47: play a library track on this PC; links that open a track in Plex.
    @app.post("/v1/library/play", tags=["library"], dependencies=[secured])
    def library_play(request: LibraryPlayRequest) -> dict[str, Any]:
        """Play by path, track_id or rating_key. Only follow a renamed path when requested."""

        try:
            return service.play_library_track(
                path=request.path,
                rating_key=request.rating_key,
                start_seconds=request.start_seconds,
                preview_seconds=request.preview_seconds,
                player=request.player,
                **request.model_dump(include={"track_id", "follow_renames"}, exclude_defaults=True),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/library/play/stop", tags=["library"], dependencies=[secured])
    def library_play_stop() -> dict[str, Any]:
        return service.stop_playback()

    @app.post("/v1/library/play/pause", tags=["library"], dependencies=[secured])
    def library_play_pause() -> dict[str, Any]:
        try:
            return service.pause_playback()
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/v1/library/play/resume", tags=["library"], dependencies=[secured])
    def library_play_resume() -> dict[str, Any]:
        try:
            return service.resume_playback()
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/v1/library/play/status", tags=["library"], dependencies=[secured])
    def library_play_status() -> dict[str, Any]:
        """Read-only: state, path, rating key, position and duration of the built-in player."""

        return service.playback_status()

    @app.post("/v1/plex/track-links", tags=["plex"], dependencies=[secured])
    def plex_track_links(request: PlexTrackLinksRequest) -> dict[str, Any]:
        """Read-only: Plex Web links for library paths and/or rating keys (never the token)."""

        try:
            return service.plex_track_links(paths=request.paths, rating_keys=request.rating_keys)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 0.7.45: Plex playlist entries follow a moved file to its successor.
    @app.post("/v1/plex/playlists/snapshot", tags=["plex"], dependencies=[secured])
    def plex_playlists_snapshot() -> dict[str, Any]:
        """Save every audio playlist to a JSON report under the data folder."""

        return service.snapshot_plex_playlists()

    @app.post("/v1/plex/playlists/carry/list", tags=["plex"], dependencies=[secured])
    def plex_playlist_carry_list(request: PlexPlaylistCarryListRequest) -> dict[str, Any]:
        """Read-only: open playlist carries and the most recent ones."""

        return service.plex_playlist_carries(states=request.states, limit=request.limit)

    @app.post("/v1/plex/playlists/carry/preview", tags=["plex"], dependencies=[secured])
    def plex_playlist_carry_preview(request: PlexPlaylistCarryPreviewRequest) -> dict[str, Any]:
        """Bind open carries, named successors and dismissals into a confirmation id."""

        return service.preview_plex_playlist_carry(
            carry_ids=request.carry_ids,
            successors=request.successors,
            dismiss=request.dismiss,
            settle=request.settle,
        )

    @app.post("/v1/plex/playlists/carry/execute", tags=["plex"], dependencies=[secured])
    def plex_playlist_carry_execute(request: PlexPlaylistCarryRequest) -> dict[str, Any]:
        """Carry an unchanged preview's playlist entries to their successors' Plex items."""

        if request.confirmation_id is None:
            raise HTTPException(status_code=400, detail="confirmation_id is required.")
        return service.execute_plex_playlist_carry(
            confirmation_id=request.confirmation_id,
            carry_ids=request.carry_ids,
            successors=request.successors,
            dismiss=request.dismiss,
            settle=request.settle,
        )

    # 0.8.x (unreleased): Plex ratings and plays follow renamed files.
    @app.post("/v1/plex/renames/user-data/list", tags=["plex"], dependencies=[secured])
    def plex_renames_user_data_list(request: PlexRenameUserDataListRequest) -> dict[str, Any]:
        """Read-only: the renamed files' recorded Plex ratings, plays and tags."""

        return _refusals_as_400(
            lambda: service.invoke("plex.renames.user_data.list", _operation_arguments(request))
        )

    @app.post("/v1/plex/renames/user-data/carry/preview", tags=["plex"], dependencies=[secured])
    def plex_renames_user_data_carry_preview(
        request: PlexRenameUserDataCarryPreviewRequest,
    ) -> dict[str, Any]:
        """Bind open rename user-data carries into a confirmation id."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.renames.user_data.carry.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/plex/renames/user-data/carry/execute", tags=["plex"], dependencies=[secured])
    def plex_renames_user_data_carry_execute(
        request: PlexRenameUserDataCarryRequest,
    ) -> dict[str, Any]:
        """Give the renamed files' new Plex items their recorded rating, plays and tags."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.renames.user_data.carry.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/plex/renames/user-data/undo", tags=["plex"], dependencies=[secured])
    def plex_renames_user_data_undo(request: PlexRenameUserDataUndoRequest) -> dict[str, Any]:
        """Undo one rename user-data carry, or every carry of one run."""

        return _refusals_as_400(
            lambda: service.invoke("plex.renames.user_data.undo", _operation_arguments(request))
        )

    @app.post("/v1/plex/playlists/repeats/audit", tags=["plex"], dependencies=[secured])
    def plex_playlists_repeats_audit(request: PlexRepeatAuditRequest) -> dict[str, Any]:
        """List static music playlists or audit one for repeated track occurrences."""
        return _refusals_as_400(
            lambda: service.invoke("plex.playlists.repeats.audit", _operation_arguments(request))
        )

    @app.post("/v1/plex/playlists/repeats/preview", tags=["plex"], dependencies=[secured])
    def plex_playlists_repeats_preview(request: PlexRepeatPreviewRequest) -> dict[str, Any]:
        """Preview exact kept and proposed removed entries and their original positions."""
        return _refusals_as_400(
            lambda: service.invoke("plex.playlists.repeats.preview", _operation_arguments(request))
        )

    @app.post("/v1/plex/playlists/repeats/prepare", tags=["plex"], dependencies=[secured])
    def plex_playlists_repeats_prepare(request: PlexRepeatPrepareRequest) -> dict[str, Any]:
        """Issue a short-lived confirmation for an exact, verified repeat removal preview."""
        return _refusals_as_400(
            lambda: service.invoke("plex.playlists.repeats.prepare", _operation_arguments(request))
        )

    @app.post("/v1/plex/playlists/repeats/execute", tags=["plex"], dependencies=[secured])
    def plex_playlists_repeats_execute(request: PlexRepeatExecuteRequest) -> dict[str, Any]:
        """Remove the confirmed repeated Plex entries by their exact playlist item IDs."""
        return _refusals_as_400(
            lambda: service.invoke("plex.playlists.repeats.execute", _operation_arguments(request))
        )

    @app.post("/v1/plex/playlists/repeats/undo", tags=["plex"], dependencies=[secured])
    def plex_playlists_repeats_undo(request: PlexRepeatUndoRequest) -> dict[str, Any]:
        """Re-add the removed Plex repeats at their original positions from a receipt."""
        return _refusals_as_400(
            lambda: service.invoke("plex.playlists.repeats.undo", _operation_arguments(request))
        )

    @app.post("/v1/plex/playlists/repeats/verify/preview", tags=["plex"], dependencies=[secured])
    def plex_playlists_repeats_verify_preview(request: PlexRepeatPreviewRequest) -> dict[str, Any]:
        """Preview the scratch playlist creation, exact re-add test and scratch deletion."""
        return _refusals_as_400(
            lambda: service.invoke(
                "plex.playlists.repeats.verify.preview", _operation_arguments(request)
            )
        )

    @app.post("/v1/plex/playlists/repeats/verify/execute", tags=["plex"], dependencies=[secured])
    def plex_playlists_repeats_verify_execute(request: PlexRepeatExecuteRequest) -> dict[str, Any]:
        """Test exact repeat restoration on a confirmed scratch playlist and delete it."""
        return _refusals_as_400(
            lambda: service.invoke(
                "plex.playlists.repeats.verify.execute", _operation_arguments(request)
            )
        )

    @app.post("/v1/plex/playlists/repeats/history", tags=["plex"], dependencies=[secured])
    def plex_playlists_repeats_history() -> dict[str, Any]:
        """Read recent repeat verification and restoration receipts for this Plex server."""
        return _refusals_as_400(lambda: service.invoke("plex.playlists.repeats.history", {}))

    @app.post("/v1/plex/playlists/m3u/preview", tags=["plex"], dependencies=[secured])
    def plex_playlists_m3u_preview(request: M3uPreviewRequest) -> dict[str, Any]:
        """Preview a new Plex playlist from an M3U file, or read another page."""
        return _refusals_as_400(
            lambda: service.invoke("plex.playlists.m3u.preview", _operation_arguments(request))
        )

    @app.post("/v1/plex/playlists/m3u/execute", tags=["plex"], dependencies=[secured])
    def plex_playlists_m3u_execute(request: M3uExecuteRequest) -> dict[str, Any]:
        """Create the confirmed new Plex playlist from an M3U file."""
        return _refusals_as_400(
            lambda: service.invoke("plex.playlists.m3u.execute", _operation_arguments(request))
        )

    @app.post("/v1/plex/playlists/m3u/undo", tags=["plex"], dependencies=[secured])
    def plex_playlists_m3u_undo(request: PlexRecipeUndoRequest) -> dict[str, Any]:
        """Undo an M3U creation or preview and confirm keeping an unfinished playlist."""
        return _refusals_as_400(
            lambda: service.invoke("plex.playlists.m3u.undo", _operation_arguments(request))
        )

    @app.post("/v1/plex/playlists/recipes/list", tags=["plex"], dependencies=[secured])
    def plex_playlists_recipes_list(request: PlexRecipeListRequest) -> dict[str, Any]:
        """List saved playlist recipes and recent change receipts."""
        return service.invoke("plex.playlists.recipes.list", _operation_arguments(request))

    @app.post("/v1/plex/playlists/recipes/save", tags=["plex"], dependencies=[secured])
    def plex_playlists_recipes_save(request: PlexRecipeSaveRequest) -> dict[str, Any]:
        """Save a playlist recipe with optional key-and-energy ordering."""
        return service.invoke("plex.playlists.recipes.save", _operation_arguments(request))

    @app.post("/v1/plex/playlists/recipes/delete/preview", tags=["plex"], dependencies=[secured])
    def plex_playlists_recipes_delete_preview(request: PlexRecipeRequest) -> dict[str, Any]:
        """Preview removing a saved recipe from this app."""
        return service.invoke(
            "plex.playlists.recipes.delete.preview", _operation_arguments(request)
        )

    @app.post("/v1/plex/playlists/recipes/delete", tags=["plex"], dependencies=[secured])
    def plex_playlists_recipes_delete(request: PlexRecipeExecuteRequest) -> dict[str, Any]:
        """Remove the confirmed saved recipe and keep the Plex playlist and change receipts."""
        return service.invoke("plex.playlists.recipes.delete", _operation_arguments(request))

    @app.post("/v1/plex/playlists/recipes/preview", tags=["plex"], dependencies=[secured])
    def plex_playlists_recipes_preview(request: PlexRecipePreviewRequest) -> dict[str, Any]:
        """Preview both orders and, when selected, the key, tempo and Energy transitions."""
        return service.invoke("plex.playlists.recipes.preview", _operation_arguments(request))

    @app.post("/v1/plex/playlists/recipes/execute", tags=["plex"], dependencies=[secured])
    def plex_playlists_recipes_execute(request: PlexRecipeExecuteRequest) -> dict[str, Any]:
        """Create or refresh a playlist after confirmation of its current preview."""
        return service.invoke("plex.playlists.recipes.execute", _operation_arguments(request))

    @app.post("/v1/plex/playlists/recipes/undo", tags=["plex"], dependencies=[secured])
    def plex_playlists_recipes_undo(request: PlexRecipeUndoRequest) -> dict[str, Any]:
        """Undo a recipe or preview and confirm keeping an unfinished Plex playlist."""
        return _refusals_as_400(
            lambda: service.invoke("plex.playlists.recipes.undo", _operation_arguments(request))
        )

    @app.post("/v1/plex/playlists/tags/read", tags=["plex"], dependencies=[secured])
    def plex_playlists_tags_read() -> dict[str, Any]:
        """Read current BPM, key and mood tags into the inventory."""
        return service.invoke("plex.playlists.tags.read", {})

    # 0.7.89: playlist entries that still point to removed duplicate copies.
    @app.post("/v1/plex/playlists/duplicate-removals/audit", tags=["plex"], dependencies=[secured])
    def plex_playlists_duplicate_removals_audit(
        request: DuplicateRemovalPlaylistsAuditRequest,
    ) -> dict[str, Any]:
        """Read-only: playlist entries that still point to removed duplicate copies, each with
        the retained copy duplicate_copies_playlist_target chooses and the action."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.playlists.duplicate_removals.audit", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/plex/playlists/duplicate-removals/repair/preview",
        tags=["plex"],
        dependencies=[secured],
    )
    def plex_playlists_duplicate_removals_repair_preview(
        request: DuplicateRemovalPlaylistRepairPreviewRequest,
    ) -> dict[str, Any]:
        """Bind every planned playlist change into a confirmation id (read-only)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.playlists.duplicate_removals.repair.preview", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/plex/playlists/duplicate-removals/repair/execute",
        tags=["plex"],
        dependencies=[secured],
    )
    def plex_playlists_duplicate_removals_repair_execute(
        request: DuplicateRemovalPlaylistRepairRequest,
    ) -> dict[str, Any]:
        """Point each stale entry at its retained copy (journaled; undo with operation_id)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.playlists.duplicate_removals.repair.execute", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/plex/playlists/duplicate-removals/repair/undo",
        tags=["plex"],
        dependencies=[secured],
    )
    def plex_playlists_duplicate_removals_repair_undo(
        request: DuplicateRemovalPlaylistRepairUndoRequest,
    ) -> dict[str, Any]:
        """Undo one playlist repair run (its operation_id)."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.playlists.duplicate_removals.repair.undo", _operation_arguments(request)
            )
        )

    @app.post(
        "/v1/plex/playlists/duplicate-removals/journal", tags=["plex"], dependencies=[secured]
    )
    def plex_playlists_duplicate_removals_journal(
        request: DuplicateRemovalPlaylistJournalRequest,
    ) -> dict[str, Any]:
        """Read-only: the playlist repair runs and their edits."""

        return _refusals_as_400(
            lambda: service.invoke(
                "plex.playlists.duplicate_removals.journal", _operation_arguments(request)
            )
        )

    return app
