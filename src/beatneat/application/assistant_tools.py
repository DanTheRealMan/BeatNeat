"""What the Assistant may read and propose: the allow-list, the tools and the privacy filter.

**Authority.** The tools read through a fixed allow-list of shared automation operations.
A separate host callback prepares the approved tag-only Apply preview. The window keeps the exact
plan and confirmation ID. Chat receives the track reference and preview status.

The ``prepare_proposals`` tool offers Deep Research. The host checks whether research of the named
tracks could start (``ProposalSink.check``) and shows the offer. The user's click starts it, and
results go through Review. Tools take track and album references (``t12``, ``a3``) issued by
the toolbox. File writes require the window's confirmation.

**Privacy.** Every result is reduced to what a chat needs (no fingerprints, no internal ids)
and filtered by the privacy level: ``tags`` (default) sends titles, artists, albums and other
tag values but no folder path or file name (a path becomes a track reference, a path inside a
text becomes "[path hidden]"); ``tags_and_paths`` adds the paths. Credential-named fields
(``security.is_sensitive_key``) and keyring references are always removed. Each result is
bounded to ``MAXIMUM_RESULT_CHARACTERS``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any, Final, Literal, Protocol

from beatneat.application.settings_profile import _MACHINE_LOCAL_FIELDS
from beatneat.domain.assistant import AssistantPrivacy, ToolCall, ToolResult, ToolSpec
from beatneat.domain.classical_credits import CreditPlan
from beatneat.domain.conductor import ConductorPlan
from beatneat.security import is_sensitive_key

# The read-only catalogue operations the Assistant may call, and nothing else. A test checks each
# against the catalogue's effect flags and that every other operation is refused.
ASSISTANT_READ_OPERATIONS: Final[frozenset[str]] = frozenset(
    {
        "library.pipeline.summary",
        "library.inventory.list",
        "library.inventory.get",
        "library.albums.list",
        "library.statistics.snapshots.get",
        "library.statistics.trend",
        "review.queue.list",
        "review.candidates.list",
        "history.recent_changes",
        "duplicates.groups.list",
        "library.duplicates.reaudit.proposals",
        "settings.get",
    }
)
PROPOSE_TOOL: Final = "prepare_proposals"
APPLY_PREVIEW_TOOL: Final = "prepare_apply_preview"
_GENRE_PREVIEW_TOOL: Final = "prepare_genre_repair_preview"
_COVER_PREVIEW_TOOL: Final = "prepare_review_cover_preview"
_SWAP_LIST_TOOL: Final = "approved_duplicate_swaps"
_SWAP_PREVIEW_TOOL: Final = "prepare_duplicate_reaudit_preview"
_MAXIMUM_PREVIEW_ITEMS: Final = 25
# The Assistant does not send machine settings such as server addresses or executable paths.
_MACHINE_LOCAL_SETTINGS: Final[frozenset[str]] = frozenset(_MACHINE_LOCAL_FIELDS)
# The most tracks one proposal request may send to Deep Research.
MAXIMUM_PROPOSAL_TRACKS: Final = 250
MAXIMUM_RESULT_CHARACTERS: Final = 12_000
# A result link that shows tracks in Library names at most this many (one SQL term each).
MAXIMUM_LINK_TRACKS: Final = 500
MAXIMUM_CONTEXT_TRACKS: Final = 25
_HIDDEN_PATH: Final = "[path hidden]"
# Drive paths, UNC paths, file URLs and absolute POSIX paths in text. The path can include
# spaces, so the match ends at a quote or the end of the line.
_ABSOLUTE_PATH: Final = re.compile(
    r"""(?:\b(?:[a-z]:[\\/]|file:/+)|\\\\|(?<![\w:/])/{1,2}(?=[^\s/]))[^"'<>|\r\n]*""",
    re.IGNORECASE,
)
_PATH_START: Final = re.compile(r"(?:[a-z]:[\\/]|file:/|\\\\|/)", re.IGNORECASE)
# A file name inside a text: a quoted one, or a word ending in an audio extension.
_AUDIO_SUFFIXES: Final = r"(?:mp3|mp2|m4a|mp4|flac|ogg|oga|ape|wma|wav|shn)"
_QUOTED_FILE_NAME: Final = re.compile(
    rf"(['\"\u2018\u201c])[^'\"\u2019\u201d\r\n]*\.{_AUDIO_SUFFIXES}(['\"\u2019\u201d])",
    re.IGNORECASE,
)
_BARE_FILE_NAME: Final = re.compile(rf"[^\s'\"<>|]+\.{_AUDIO_SUFFIXES}\b", re.IGNORECASE)
_HIDDEN_FILE: Final = "[file name hidden]"
_PATH_KEYS: Final = frozenset({"path", "source", "target", "root", "folder", "directory"})
_DROPPED_KEYS: Final = frozenset(
    {
        "fingerprint",
        "current_fingerprint_id",
        "inventory_record_id",
        "id",
        "normalized_path",
        "provider_recording_id",
        "provider_release_id",
        "release_group_id",
        "top_candidate_id",
        "operation_id",
        "operation_ids",
        "undo_operation",
        "modified_time_ns",
    }
)
_PIPELINE_CHOICES: Final = (
    "all",
    "review_required",
    "unresolved",
    "not_fingerprinted",
    "ready_to_identify",
    "failures",
    "integrity_attention",
    "damaged_source",
)


class AssistantRefusal(Exception):
    """A tool call the Assistant may not make (an operation outside the allow-list, a bad
    argument, an unknown reference); its message is returned to the model as the result."""


@dataclass(frozen=True, slots=True)
class ResultLink:
    """A button under an answer: show tracks in Library, review them, or open a workspace."""

    kind: Literal["library_search", "library_tracks", "review_tracks", "workspace"]
    label: str
    text: str = ""
    paths: tuple[str, ...] = ()
    workspace: str = ""


@dataclass(frozen=True, slots=True)
class ProposalRequest:
    """Exact tracks the Assistant asks Deep Research to prepare proposals for, and why."""

    paths: tuple[str, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class ProposalCheck:
    """Whether the research could start now (it is not started); ``message`` says why not, or
    what it would do, in plain words; ``tracks`` is how many tracks it would research."""

    allowed: bool
    message: str
    tracks: int = 0


@dataclass(frozen=True, slots=True)
class ProposalOutcome:
    """Whether the host started the research (on the user's click); ``message`` says what
    happened in plain words."""

    started: bool
    message: str


class ProposalSink(Protocol):
    """The host's propose path: whether Deep Research of exact tracks could start. It never
    starts anything; the user starts an offer with a click."""

    def check(self, request: ProposalRequest) -> ProposalCheck: ...


OFFERED_NOT_STARTED: Final = (
    "Offered to the user; not started yet. Deep Research starts only if the user clicks Start "
    "Deep Research, so no proposals exist yet. Tell the user what you offered and why; never say "
    "that proposals were prepared or that research is running."
)


@dataclass(frozen=True, slots=True)
class ApplyPreview:
    """A prepared Apply plan held by the window. Its authority stays out of chat."""

    path: Path
    candidate_id: str
    confirmation_id: str
    backup_path: Path
    changes: tuple[tuple[str, str], ...]
    media_server_warning: str | None = None


@dataclass(frozen=True, slots=True)
class GenreRepairPreview:
    """The named files and exact shared genre repair preview."""

    paths: tuple[Path, ...]
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ReviewCoverPreview:
    """The one-file artwork preview and the image the window displays."""

    path: Path
    document: dict[str, Any]
    image: bytes
    decision_id: str


@dataclass(frozen=True, slots=True)
class DuplicateReauditPreview:
    """The shared duplicate preview with the approved groups it names."""

    document: dict[str, Any]


type ChangePreview = GenreRepairPreview | ReviewCoverPreview | DuplicateReauditPreview


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    """One tool call's result for the model, its plain activity name and its links."""

    result: ToolResult
    activity: str
    links: tuple[ResultLink, ...] = ()
    # The offer the user may start (prepare_proposals); never started by the tool itself.
    proposal: ProposalRequest | None = None
    apply_preview: ApplyPreview | None = None
    change_preview: ChangePreview | None = None


@dataclass(frozen=True, slots=True)
class ContextTrack:
    """A track the user has selected, as the panel's context names it."""

    path: str
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    year: int | None = None
    genre: str | None = None


@dataclass(frozen=True, slots=True)
class AssistantContext:
    """What the Assistant sees: the workspace and the selected tracks."""

    workspace: str
    tracks: tuple[ContextTrack, ...] = ()

    @property
    def summary(self) -> str:
        count = len(self.tracks)
        if not count:
            return self.workspace
        noun = "selected track" if count == 1 else "selected tracks"
        return f"{self.workspace} · {count:,} {noun}"


@dataclass(slots=True)
class _References:
    """Track and album references of one conversation (path -> ``t1``; ``a1`` -> paths)."""

    track_by_path: dict[str, str] = field(default_factory=dict)
    path_by_track: dict[str, str] = field(default_factory=dict)
    album_paths: dict[str, tuple[str, ...]] = field(default_factory=dict)
    swap_by_key: dict[str, str] = field(default_factory=dict)
    key_by_swap: dict[str, str] = field(default_factory=dict)

    def swap(self, key: str) -> str:
        reference = self.swap_by_key.setdefault(key, f"d{len(self.swap_by_key) + 1}")
        self.key_by_swap[reference] = key
        return reference

    def track(self, path: str) -> str:
        key = str(PureWindowsPath(path)).casefold()
        existing = self.track_by_path.get(key)
        if existing is not None:
            return existing
        reference = f"t{len(self.path_by_track) + 1}"
        self.track_by_path[key] = reference
        self.path_by_track[reference] = path
        return reference

    def album(self, paths: Sequence[str]) -> str:
        reference = f"a{len(self.album_paths) + 1}"
        self.album_paths[reference] = tuple(paths)
        return reference


def _schema(properties: Mapping[str, Any], required: Sequence[str] = ()) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": list(required),
        "additionalProperties": False,
    }


_LIMIT = {"type": "integer", "minimum": 1, "maximum": 100, "description": "Rows to return."}
_OFFSET = {"type": "integer", "minimum": 0, "description": "Rows to skip (paging)."}
_TRACK = {"type": "string", "description": "A track reference such as t12 from an earlier result."}

TOOL_SPECS: Final[tuple[ToolSpec, ...]] = (
    ToolSpec(
        "library_search",
        "Find tracks in the Library. Matches the text against title, artist, album and file name "
        "(case-insensitive); an empty text lists every track. Returns the total and one page of "
        "tracks with their tags, format, length, bit rate, whether they have a cover, their "
        "Review state and a track reference.",
        _schema(
            {
                "text": {"type": "string", "maxLength": 200, "description": "Words to match."},
                "status": {
                    "type": "string",
                    "enum": list(_PIPELINE_CHOICES),
                    "description": "Only tracks in this state (default all).",
                },
                "limit": _LIMIT,
                "offset": _OFFSET,
            }
        ),
    ),
    ToolSpec(
        "library_albums",
        "List the Library's albums (grouped by album artist and album title) with their track "
        "count, how many tracks have an embedded cover, years, genre and formats. Filter by text "
        "and by covers: missing (no track has a cover), partial (some do) or any.",
        _schema(
            {
                "text": {"type": "string", "maxLength": 200},
                "covers": {"type": "string", "enum": ["any", "missing", "partial"]},
                "limit": _LIMIT,
                "offset": _OFFSET,
            }
        ),
    ),
    ToolSpec(
        "track_details",
        "Every stored detail of one track: tags, credits, audio facts, its state and why it is "
        "unresolved or damaged. If recording_check_pending is true, the listener must hear the "
        "current file before individual approval.",
        _schema({"track": _TRACK}, ["track"]),
    ),
    ToolSpec(
        "track_proposals",
        "The proposals (candidate corrections with their evidence summary and confidence) "
        "stored for one track.",
        _schema({"track": _TRACK, "limit": {"type": "integer", "minimum": 1, "maximum": 10}}),
    ),
    ToolSpec(
        "review_queue",
        "The proposals waiting in Review: each track's current and proposed title, artist, "
        "album, date and genre, the provider, confidence and why. If recording_check_pending is "
        "true, the listener must hear the current file before individual approval.",
        _schema(
            {
                "limit": _LIMIT,
                "offset": _OFFSET,
                "undecided_only": {
                    "type": "boolean",
                    "description": "Leave out tracks a reviewer decision already governs.",
                },
            }
        ),
    ),
    ToolSpec(
        "library_progress",
        "How many tracks are at each stage: applied, approved, waiting in Review, needing "
        "attention, being prepared, without changes.",
        _schema({}),
    ),
    ToolSpec(
        "library_statistics",
        "The latest snapshot of the Library's aggregate statistics: tracks, albums, artists, "
        "formats, bit rates, lengths, identification, covers, genres, years and decades, "
        "proposals, duplicates and recent changes. Counts only.",
        _schema({}),
    ),
    ToolSpec(
        "statistics_trend",
        "How the Library's statistics changed over the last days (identification, covers, "
        "duplicates, proposals) and what was applied.",
        _schema({"days": {"type": "integer", "minimum": 1, "maximum": 3650}}),
    ),
    ToolSpec(
        "recent_changes",
        "The latest changes written to files (tag writes, moves, covers, removals, undos), "
        "newest first.",
        _schema({"limit": {"type": "integer", "minimum": 1, "maximum": 20}}),
    ),
    ToolSpec(
        "duplicate_groups",
        "Groups of copies of the same recording found by their sound, with each copy's details.",
        _schema({"limit": {"type": "integer", "minimum": 1, "maximum": 20}, "offset": _OFFSET}),
    ),
    ToolSpec(
        "settings_read",
        "Read the current settings (including the album-choice and naming rules) with each "
        "setting's label as Settings shows it. Optionally only keys containing some text, such "
        "as album_choice or naming.",
        _schema({"contains": {"type": "string", "maxLength": 60}}),
    ),
    ToolSpec(
        APPLY_PREVIEW_TOOL,
        "Prepare a tag-only Apply preview for one track with an already approved Review proposal. "
        "Use a track reference from an earlier result. The user sees the exact changes and can "
        "confirm in BeatNeat. This tool never applies the changes.",
        _schema({"track": {"type": "string"}}, ["track"]),
    ),
    ToolSpec(
        _GENRE_PREVIEW_TOOL,
        "Prepare the genre repair of the exact tracks named by the user. Use track references "
        "from earlier results. Uses stored evidence and keeps every file at its current path. "
        "The user reviews and confirms the preview in BeatNeat.",
        _schema(
            {
                "tracks": {
                    "type": "array",
                    "items": _TRACK,
                    "minItems": 1,
                    "maxItems": _MAXIMUM_PREVIEW_ITEMS,
                }
            },
            ["tracks"],
        ),
    ),
    ToolSpec(
        _COVER_PREVIEW_TOOL,
        "Prepare a one-file preview of the cover the user already saved for this track in "
        "Review. Use a track reference from an earlier result. The user sees the image and "
        "decides whether to confirm in BeatNeat.",
        _schema({"track": _TRACK}, ["track"]),
    ),
    ToolSpec(
        _SWAP_LIST_TOOL,
        "List re-audit swaps the user already approved in Past removals to review. Returns "
        "swap references for preparing an exact preview.",
        _schema({"limit": _LIMIT, "offset": _OFFSET}),
    ),
    ToolSpec(
        _SWAP_PREVIEW_TOOL,
        "Prepare the preview of exact re-audit swaps the user named, using swap references "
        "from approved_duplicate_swaps. The user sees the restore and recycle effects and "
        "decides whether to confirm in BeatNeat.",
        _schema(
            {
                "swaps": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": _MAXIMUM_PREVIEW_ITEMS,
                }
            },
            ["swaps"],
        ),
    ),
    ToolSpec(
        PROPOSE_TOOL,
        "Offer the user to prepare proposals for exact tracks with Deep Research, which "
        "researches each track's original album, date and credits under the user's own "
        "album-choice rules and stores the results as normal proposals in Review. This only "
        "offers: the research starts when the user clicks Start Deep Research, and nothing is "
        "written to any file; the user then reviews, approves and applies the proposals. Use "
        "track or album references from earlier results (at most 250 tracks).",
        _schema(
            {
                "tracks": {"type": "array", "items": {"type": "string"}, "maxItems": 250},
                "albums": {"type": "array", "items": {"type": "string"}, "maxItems": 100},
                "reason": {
                    "type": "string",
                    "maxLength": 300,
                    "description": "Why, in one plain sentence the user will read.",
                },
            },
            ["reason"],
        ),
    ),
)
TOOL_NAMES: Final[frozenset[str]] = frozenset(spec.name for spec in TOOL_SPECS)
_ACTIVITY: Final[dict[str, str]] = {
    "library_search": "library search",
    "library_albums": "albums",
    "track_details": "track details",
    "track_proposals": "a track's proposals",
    "review_queue": "Review queue",
    "library_progress": "library progress",
    "library_statistics": "library statistics",
    "statistics_trend": "statistics trend",
    "recent_changes": "recent changes",
    "duplicate_groups": "duplicates",
    "settings_read": "settings",
    PROPOSE_TOOL: "proposals",
    APPLY_PREVIEW_TOOL: "Apply preview",
    _GENRE_PREVIEW_TOOL: "genre repair preview",
    _COVER_PREVIEW_TOOL: "reviewed cover preview",
    _SWAP_LIST_TOOL: "approved duplicate swaps",
    _SWAP_PREVIEW_TOOL: "duplicate re-audit preview",
}


def _length(seconds: object) -> str | None:
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds <= 0:
        return None
    whole = round(float(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


def _year(record: Mapping[str, Any]) -> int | None:
    year = record.get("year")
    if isinstance(year, int) and not isinstance(year, bool):
        return year
    date = record.get("date")
    if isinstance(date, str) and len(date) >= 4 and date[:4].isdigit():
        return int(date[:4])
    return None


def _bounded_int(arguments: Mapping[str, Any], name: str, default: int, low: int, high: int) -> int:
    value: object = arguments.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise AssistantRefusal(f"{name} must be a whole number from {low} to {high}.")
    if not low <= value <= high:
        raise AssistantRefusal(f"{name} must be from {low} to {high}.")
    return value


def _text(arguments: Mapping[str, Any], name: str, maximum: int) -> str:
    value = arguments.get(name, "")
    if not isinstance(value, str):
        raise AssistantRefusal(f"{name} must be text.")
    clean = " ".join(value.split())
    if len(clean) > maximum or "\x00" in clean:
        raise AssistantRefusal(f"{name} must be at most {maximum} characters.")
    return clean


def _without_paths_in_text(text: str, *, keep_names: bool) -> str:
    """``text`` with folder paths and audio file names it quotes replaced."""

    hidden = _ABSOLUTE_PATH.sub(_HIDDEN_PATH, text)
    if keep_names:
        return hidden
    hidden = _QUOTED_FILE_NAME.sub(lambda match: f"{match[1]}{_HIDDEN_FILE}{match[2]}", hidden)
    return _BARE_FILE_NAME.sub(_HIDDEN_FILE, hidden)


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count:,} {singular if count == 1 else (plural or singular + 's')}"


class AssistantToolbox:
    """The tools of one conversation: run them through the allow-list and the privacy filter.

    ``invoke`` delegates allow-listed reads to the shared automation service.
    The host's preview callbacks return window-only results.
    """

    def __init__(
        self,
        invoke: Callable[[str, dict[str, Any]], dict[str, Any]],
        *,
        privacy: AssistantPrivacy = "tags",
        proposals: ProposalSink | None = None,
        preview_apply: Callable[[Path, str], dict[str, Any]] | None = None,
        preview_genres: Callable[[tuple[Path, ...]], GenreRepairPreview] | None = None,
        preview_cover: Callable[[Path], ReviewCoverPreview] | None = None,
        preview_swaps: Callable[[tuple[str, ...]], DuplicateReauditPreview] | None = None,
        setting_labels: Mapping[str, str] | None = None,
    ) -> None:
        self._invoke = invoke
        self.privacy: AssistantPrivacy = privacy
        self._proposals = proposals
        self._preview_apply = preview_apply
        self._preview_genres = preview_genres
        self._preview_cover = preview_cover
        self._preview_swaps = preview_swaps
        self._setting_labels = dict(setting_labels or {})
        self._references = _References()

    @property
    def specs(self) -> tuple[ToolSpec, ...]:
        return TOOL_SPECS

    @property
    def shows_paths(self) -> bool:
        return self.privacy == "tags_and_full_paths"

    @property
    def shows_names(self) -> bool:
        return self.privacy != "tags"

    # -- the gate -----------------------------------------------------------------------------

    def call_operation(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call one catalogue operation, only when it is on the read-only allow-list."""

        if operation not in ASSISTANT_READ_OPERATIONS:
            raise AssistantRefusal(
                f"The Assistant may not call {operation}: it only reads, and it proposes changes "
                "through prepare_proposals."
            )
        return self._invoke(operation, dict(arguments))

    # -- references ---------------------------------------------------------------------------

    def path_of(self, reference: object) -> str:
        if not isinstance(reference, str) or reference not in self._references.path_by_track:
            raise AssistantRefusal(
                f"Unknown track reference {reference!r}; use a reference from an earlier result."
            )
        return self._references.path_by_track[reference]

    def track_reference(self, path: str) -> str:
        return self._references.track(path)

    # -- running a tool -----------------------------------------------------------------------

    def run(self, call: ToolCall) -> ToolOutcome:
        """Run one tool call; a refusal or a failed read becomes an error result, never raised."""

        activity = _ACTIVITY.get(call.name, call.name)
        handler = self._handlers().get(call.name)
        if handler is None:
            return ToolOutcome(
                ToolResult(call.call_id, call.name, f"There is no tool named {call.name}.", True),
                activity,
            )
        try:
            if "_invalid_arguments" in call.arguments:
                raise AssistantRefusal("The arguments were not valid JSON.")
            return handler(call)
        except AssistantRefusal as refusal:
            return ToolOutcome(ToolResult(call.call_id, call.name, str(refusal), True), activity)
        except (ValueError, LookupError, TypeError) as error:
            message = _without_paths_in_text(str(error), keep_names=False) or type(error).__name__
            return ToolOutcome(
                ToolResult(call.call_id, call.name, f"The read failed: {message[:300]}", True),
                activity,
            )

    def _handlers(self) -> dict[str, Callable[[ToolCall], ToolOutcome]]:
        return {
            "library_search": self._library_search,
            "library_albums": self._library_albums,
            "track_details": self._track_details,
            "track_proposals": self._track_proposals,
            "review_queue": self._review_queue,
            "library_progress": self._library_progress,
            "library_statistics": self._library_statistics,
            "statistics_trend": self._statistics_trend,
            "recent_changes": self._recent_changes,
            "duplicate_groups": self._duplicate_groups,
            "settings_read": self._settings_read,
            PROPOSE_TOOL: self._prepare_proposals,
            APPLY_PREVIEW_TOOL: self._prepare_apply_preview,
            _GENRE_PREVIEW_TOOL: self._prepare_genre_repair_preview,
            _COVER_PREVIEW_TOOL: self._prepare_review_cover_preview,
            _SWAP_LIST_TOOL: self._approved_duplicate_swaps,
            _SWAP_PREVIEW_TOOL: self._prepare_duplicate_reaudit_preview,
        }

    def _outcome(
        self,
        call: ToolCall,
        document: Mapping[str, Any],
        links: Iterable[ResultLink] = (),
    ) -> ToolOutcome:
        return ToolOutcome(
            ToolResult(call.call_id, call.name, bounded_json(document)),
            _ACTIVITY[call.name],
            tuple(links),
        )

    # -- tracks -------------------------------------------------------------------------------

    def compact_track(self, record: Mapping[str, Any], *, detailed: bool = False) -> dict[str, Any]:
        """A track as the model sees it: tags, facts, state and its reference."""

        path = str(record.get("path") or "")
        filename = str(record.get("filename") or PureWindowsPath(path).name)
        suffix = PureWindowsPath(filename).suffix.lstrip(".").lower()
        bitrate = record.get("bitrate")
        compact: dict[str, Any] = {
            "track": self._references.track(path) if path else None,
            "title": record.get("title"),
            "artist": record.get("artist"),
            "album": record.get("album"),
            "album_artist": record.get("album_artist"),
            "track_number": record.get("track_number"),
            "disc_number": record.get("disc_number"),
            "year": _year(record),
            "genre": record.get("genre"),
            "format": suffix or None,
            "length": _length(record.get("duration_seconds")),
            "bitrate_kbps": round(bitrate / 1000)
            if isinstance(bitrate, int) and not isinstance(bitrate, bool) and bitrate > 0
            else None,
            "has_cover": bool(record.get("artwork_count")),
            "review_state": record.get("review_state"),
            "identification_state": record.get("identification_state"),
        }
        integrity = record.get("integrity_class")
        if integrity not in {None, "pass", "not_checked"}:
            compact["integrity"] = integrity
        if detailed:
            size = record.get("size_bytes")
            compact.update(
                {
                    "composer": record.get("composer"),
                    "producer": record.get("producer"),
                    "publisher": record.get("publisher"),
                    "date": record.get("date"),
                    "track_total": record.get("track_total"),
                    "disc_total": record.get("disc_total"),
                    "sample_rate": record.get("sample_rate"),
                    "channels": record.get("channels"),
                    "size_mb": round(size / 1_000_000, 1)
                    if isinstance(size, int) and not isinstance(size, bool)
                    else None,
                    "proposals": record.get("candidate_count"),
                    "confidence": record.get("confidence_score"),
                    "unresolved_reason": record.get("unresolved_reason"),
                    "recording_check_pending": record.get("recording_check_pending"),
                    "damage_summary": record.get("damage_summary"),
                }
            )
        if self.shows_names and path:
            compact["path"] = path
        clean: dict[str, Any] = self.redacted(
            {key: value for key, value in compact.items() if value is not None}
        )
        return clean

    def describe_context(self, context: AssistantContext) -> str:
        """The context block sent with the user's message."""

        tracks = [
            self.compact_track(
                {
                    "path": track.path,
                    "title": track.title,
                    "artist": track.artist,
                    "album": track.album,
                    "album_artist": track.album_artist,
                    "year": track.year,
                    "genre": track.genre,
                }
            )
            for track in context.tracks[:MAXIMUM_CONTEXT_TRACKS]
        ]
        for track in tracks:
            # Only the selection's tags: no state or cover facts were read for it.
            track.pop("has_cover", None)
        document: dict[str, Any] = {"workspace": context.workspace}
        if context.tracks:
            document["selected_tracks"] = len(context.tracks)
            document["tracks"] = tracks
            if len(context.tracks) > MAXIMUM_CONTEXT_TRACKS:
                document["note"] = f"Only the first {MAXIMUM_CONTEXT_TRACKS} are listed."
        return json.dumps(document, ensure_ascii=False, separators=(",", ":"))

    def _library_search(self, call: ToolCall) -> ToolOutcome:
        arguments = call.arguments
        text = _text(arguments, "text", 200)
        status = arguments.get("status", "all")
        if status not in _PIPELINE_CHOICES:
            raise AssistantRefusal("status must be one of: " + ", ".join(_PIPELINE_CHOICES) + ".")
        limit = _bounded_int(arguments, "limit", 25, 1, 100)
        offset = _bounded_int(arguments, "offset", 0, 0, 10_000_000)
        result = self.call_operation(
            "library.inventory.list",
            {"limit": limit, "offset": offset, "pipeline": status, "text": text},
        )
        items = [item for item in result.get("items", ()) if isinstance(item, dict)]
        total = int(result.get("total") or 0)
        tracks = [self.compact_track(item) for item in items]
        links: list[ResultLink] = []
        if total:
            label = f"Show the {_plural(total, 'track')} in Library"
            if text and status == "all":
                links.append(ResultLink("library_search", label, text=text))
            elif total <= limit:
                links.append(
                    ResultLink(
                        "library_tracks",
                        label,
                        paths=tuple(str(item.get("path")) for item in items),
                    )
                )
        return self._outcome(call, {"total": total, "offset": offset, "tracks": tracks}, links)

    def _library_albums(self, call: ToolCall) -> ToolOutcome:
        arguments = call.arguments
        text = _text(arguments, "text", 200)
        covers = arguments.get("covers", "any")
        if covers not in {"any", "missing", "partial"}:
            raise AssistantRefusal("covers must be any, missing or partial.")
        limit = _bounded_int(arguments, "limit", 25, 1, 100)
        offset = _bounded_int(arguments, "offset", 0, 0, 10_000_000)
        result = self.call_operation(
            "library.albums.list",
            {
                "limit": limit,
                "offset": offset,
                "text": text,
                "covers": covers,
                "include_paths": True,
            },
        )
        albums: list[dict[str, Any]] = []
        every_path: list[str] = []
        for item in result.get("albums", ()):
            if not isinstance(item, dict):
                continue
            paths = tuple(str(path) for path in item.get("paths", ()) if isinstance(path, str))
            every_path.extend(paths)
            album = {
                "album": self._references.album(paths),
                "title": item.get("album"),
                "album_artist": item.get("album_artist"),
                "tracks": item.get("tracks"),
                "with_cover": item.get("tracks_with_cover"),
                "years": item.get("years"),
                "genre": item.get("genre"),
                "formats": item.get("formats"),
            }
            albums.append({key: value for key, value in album.items() if value not in (None, [])})
        total = int(result.get("total") or 0)
        links: list[ResultLink] = []
        if albums and len(every_path) <= MAXIMUM_LINK_TRACKS:
            shown = len(albums)
            label = (
                f"Show the {_plural(total, 'album')} in Library"
                if shown == total
                else f"Show these {_plural(shown, 'album')} in Library"
            )
            links.append(ResultLink("library_tracks", label, paths=tuple(every_path)))
        return self._outcome(
            call,
            self.redacted({"total": total, "offset": offset, "albums": albums}),
            links,
        )

    def _track_details(self, call: ToolCall) -> ToolOutcome:
        path = self.path_of(call.arguments.get("track"))
        record = self.call_operation("library.inventory.get", {"path": path})
        return self._outcome(call, self.compact_track(record, detailed=True))

    def _track_proposals(self, call: ToolCall) -> ToolOutcome:
        path = self.path_of(call.arguments.get("track"))
        limit = _bounded_int(call.arguments, "limit", 5, 1, 10)
        result = self.call_operation("review.candidates.list", {"path": path, "limit": limit})
        proposals = []
        for item in result.get("items", ()):
            if not isinstance(item, dict):
                continue
            proposal = {
                "provider": item.get("provider"),
                "title": item.get("title"),
                "artist": item.get("artist"),
                "album": item.get("album"),
                "album_artist": item.get("album_artist"),
                "date": item.get("original_release_date") or item.get("release_date"),
                "genre": item.get("genre"),
                "edition": item.get("edition"),
                "confidence": item.get("confidence_score"),
                "status": item.get("status"),
                "evidence": item.get("query_summary"),
            }
            proposals.append({key: value for key, value in proposal.items() if value is not None})
        return self._outcome(
            call,
            self.redacted({"track": call.arguments.get("track"), "proposals": proposals}),
            (ResultLink("review_tracks", "Review this track", paths=(path,)),),
        )

    def _review_queue(self, call: ToolCall) -> ToolOutcome:
        limit = _bounded_int(call.arguments, "limit", 25, 1, 100)
        offset = _bounded_int(call.arguments, "offset", 0, 0, 10_000_000)
        undecided = call.arguments.get("undecided_only", False)
        if not isinstance(undecided, bool):
            raise AssistantRefusal("undecided_only must be true or false.")
        result = self.call_operation(
            "review.queue.list", {"limit": limit, "offset": offset, "undecided_only": undecided}
        )
        rows = []
        for item in result.get("items", ()):
            if not isinstance(item, dict):
                continue
            row = {
                "track": self._references.track(str(item.get("path"))),
                "current": {
                    "title": item.get("current_title"),
                    "artist": item.get("current_artist"),
                    "album": item.get("current_album"),
                    "date": item.get("current_date"),
                    "genre": item.get("current_genre"),
                },
                "proposed": {
                    "title": item.get("proposed_title"),
                    "artist": item.get("proposed_artist"),
                    "album": item.get("proposed_album"),
                    "date": item.get("proposed_date"),
                    "genre": item.get("proposed_genre"),
                },
                "provider": item.get("provider"),
                "confidence": item.get("confidence_score"),
                "change": item.get("effective_change_state"),
                "recording_check_pending": item.get("recording_check_pending"),
                "reason": item.get("reason"),
            }
            if self.shows_names:
                row["path"] = item.get("path")
            rows.append(row)
        return self._outcome(
            call,
            self.redacted({"count": len(rows), "offset": offset, "proposals": rows}),
            (ResultLink("workspace", "Open Review", workspace="review"),) if rows else (),
        )

    def _library_progress(self, call: ToolCall) -> ToolOutcome:
        return self._outcome(
            call, self.redacted(self.call_operation("library.pipeline.summary", {}))
        )

    def _library_statistics(self, call: ToolCall) -> ToolOutcome:
        result = self.call_operation("library.statistics.snapshots.get", {"latest": True})
        snapshot = result.get("snapshot")
        if not snapshot:
            return self._outcome(
                call,
                {
                    "snapshot": None,
                    "note": "No statistics snapshot yet; use library_progress and "
                    "library_search instead.",
                },
            )
        return self._outcome(call, self.redacted({"snapshot": snapshot}))

    def _statistics_trend(self, call: ToolCall) -> ToolOutcome:
        days = _bounded_int(call.arguments, "days", 30, 1, 3650)
        result = self.call_operation("library.statistics.trend", {"days": days})
        result.pop("collection", None)
        return self._outcome(call, self.redacted(result))

    def _recent_changes(self, call: ToolCall) -> ToolOutcome:
        limit = _bounded_int(call.arguments, "limit", 10, 1, 20)
        result = self.call_operation("history.recent_changes", {"limit": limit})
        result.pop("folding", None)
        result.pop("latest_undo", None)
        if not self.shows_names:
            # A one-file row names its file: its name is part of its path.
            for change in result.get("changes", ()):
                if isinstance(change, dict):
                    change.pop("name", None)
        return self._outcome(
            call,
            self.redacted(result),
            (ResultLink("workspace", "Open Activity", workspace="history"),),
        )

    def _duplicate_groups(self, call: ToolCall) -> ToolOutcome:
        limit = _bounded_int(call.arguments, "limit", 10, 1, 20)
        offset = _bounded_int(call.arguments, "offset", 0, 0, 10_000_000)
        result = self.call_operation(
            "duplicates.groups.list", {"limit": limit, "offset": offset, "member_limit": 8}
        )
        return self._outcome(
            call,
            self.redacted(result),
            (ResultLink("workspace", "Open Duplicates", workspace="duplicates"),),
        )

    def _settings_read(self, call: ToolCall) -> ToolOutcome:
        contains = _text(call.arguments, "contains", 60).casefold()
        settings = self.call_operation("settings.get", {})
        chosen: dict[str, Any] = {}
        for key, value in sorted(settings.items()):
            if contains and contains not in key.casefold():
                continue
            if is_sensitive_key(key) or key.endswith("_credential_ref"):
                continue
            if key in _MACHINE_LOCAL_SETTINGS:
                # This computer's folders, programs, servers and credential references.
                continue
            label = self._setting_labels.get(key)
            chosen[key] = {"value": value, "label": label} if label else {"value": value}
            if len(chosen) >= 120:
                break
        return self._outcome(
            call,
            self.redacted(
                {
                    "settings": chosen,
                    "note": "Name a setting by its label when you tell the user about it.",
                }
            ),
        )

    # -- the propose path ---------------------------------------------------------------------

    def _prepare_apply_preview(self, call: ToolCall) -> ToolOutcome:
        if set(call.arguments) != {"track"}:
            raise AssistantRefusal("Provide exactly one track reference.")
        track = call.arguments["track"]
        path = self.path_of(track)
        records = self.call_operation("review.candidates.list", {"path": path}).get("items", ())
        approved = [
            row["id"]
            for row in records
            if isinstance(row, dict)
            and row.get("status") == "selected"
            and isinstance(row.get("id"), str)
            and row["id"]
            and not row.get("reviewer_rejected")
        ]
        if len(approved) != 1:
            raise AssistantRefusal("Approve an exact proposal for this track in Review first.")
        if self._preview_apply is None:
            raise AssistantRefusal("Preparing an Apply preview requires the desktop window.")
        try:
            preview = self._preview_apply(Path(path), approved[0])
        except (ValueError, LookupError, TypeError):
            raise AssistantRefusal("The approved proposal could not be previewed.") from None
        if preview.get("writable") is not True:
            raise AssistantRefusal("The approved proposal did not pass the write checks.")
        if preview.get("requires_source_removal") is not False or (
            preview.get("path_change_kind") != "none"
        ):
            raise AssistantRefusal("The approved proposal cannot be applied here as tags only.")
        confirmation_id = preview.get("confirmation_id")
        manifest = preview.get("manifest")
        if (
            not isinstance(confirmation_id, str)
            or not confirmation_id
            or not isinstance(manifest, dict)
            or not isinstance(manifest.get("managed_values"), dict)
            or not isinstance(manifest.get("backup_path"), str)
            or not manifest["backup_path"]
        ):
            raise AssistantRefusal("The Apply preview did not include a complete confirmation.")
        return ToolOutcome(
            ToolResult(
                call.call_id,
                call.name,
                bounded_json(
                    {
                        "track": track,
                        "status": "Preview ready. The user confirms it in BeatNeat.",
                    }
                ),
            ),
            _ACTIVITY[call.name],
            apply_preview=ApplyPreview(
                Path(path),
                approved[0],
                confirmation_id,
                Path(manifest["backup_path"]),
                tuple(
                    (
                        key.replace("_", " ").capitalize(),
                        ConductorPlan.from_document(value).description
                        if key == "conductor"
                        else CreditPlan.from_document(value).description
                        if key in {"orchestra", "soloists"}
                        else json.dumps(value, ensure_ascii=False),
                    )
                    for key, value in manifest["managed_values"].items()
                    if value is not None and value != []
                ),
                media_server_warning=preview.get("media_server_warning"),
            ),
        )

    def _preview_references(self, call: ToolCall, name: str) -> list[str]:
        values = call.arguments.get(name)
        if (
            set(call.arguments) != {name}
            or not isinstance(values, list)
            or not 1 <= len(values) <= _MAXIMUM_PREVIEW_ITEMS
            or any(not isinstance(value, str) for value in values)
        ):
            raise AssistantRefusal(
                f"Name 1 to {_MAXIMUM_PREVIEW_ITEMS} {name} by their references."
            )
        return list(dict.fromkeys(values))

    def _prepared_change(self, call: ToolCall, preview: ChangePreview, count: int) -> ToolOutcome:
        if not preview.document.get("confirmation_id") or count < 1:
            raise AssistantRefusal("The preview has no changes to confirm.")
        return ToolOutcome(
            ToolResult(
                call.call_id,
                call.name,
                bounded_json(
                    {
                        "count": count,
                        "status": "Preview ready. The user confirms it in BeatNeat.",
                    }
                ),
            ),
            _ACTIVITY[call.name],
            change_preview=preview,
        )

    def _prepare_genre_repair_preview(self, call: ToolCall) -> ToolOutcome:
        paths = tuple(
            Path(self.path_of(track)) for track in self._preview_references(call, "tracks")
        )
        if self._preview_genres is None:
            raise AssistantRefusal("Preparing a genre repair preview requires the desktop window.")
        preview = self._preview_genres(paths)
        return self._prepared_change(call, preview, int(preview.document.get("file_count") or 0))

    def _prepare_review_cover_preview(self, call: ToolCall) -> ToolOutcome:
        if set(call.arguments) != {"track"}:
            raise AssistantRefusal("Provide exactly one track reference.")
        path = Path(self.path_of(call.arguments["track"]))
        if self._preview_cover is None:
            raise AssistantRefusal(
                "Preparing a reviewed cover preview requires the desktop window."
            )
        return self._prepared_change(call, self._preview_cover(path), 1)

    def _approved_duplicate_swaps(self, call: ToolCall) -> ToolOutcome:
        limit = _bounded_int(call.arguments, "limit", 25, 1, 100)
        offset = _bounded_int(call.arguments, "offset", 0, 0, 10_000_000)
        result = self.call_operation(
            "library.duplicates.reaudit.proposals",
            {"states": ["approved"], "limit": limit, "offset": offset},
        )
        swaps = []
        for item in result.get("proposals", ()):
            if not isinstance(item, dict) or item.get("state") != "approved":
                continue
            key = item.get("key")
            if not isinstance(key, str) or not key:
                continue
            swaps.append(
                {
                    "swap": self._references.swap(key),
                    "verdict": item.get("verdict"),
                    "reason": item.get("reason"),
                    "keep": self._swap_copies(item.get("keep", ())),
                    "recycle": self._swap_copies(item.get("recycle", ())),
                }
            )
        return self._outcome(
            call,
            self.redacted(
                {
                    "swaps": swaps,
                    "total": result.get("total"),
                    "next_offset": result.get("next_offset"),
                }
            ),
            (ResultLink("workspace", "Open Duplicates", workspace="duplicates"),),
        )

    def _swap_copies(self, copies: object) -> list[dict[str, Any]]:
        if not isinstance(copies, (list, tuple)):
            return []
        rows = [
            {
                key: copy[key]
                for key in ("path", "title", "artist", "album", "format", "quality", "restored")
                if key in copy
            }
            for copy in copies[:12]
            if isinstance(copy, Mapping)
        ]
        if rows and "title" not in rows[0] and isinstance(rows[0].get("path"), str):
            # Older proposals kept the paths and quality, without the tag names used in chat.
            first = rows[0]
            try:
                record = self.call_operation("library.inventory.get", {"path": first["path"]})
            except (ValueError, LookupError):
                pass
            else:
                first.update({key: record.get(key) for key in ("title", "artist", "album")})
        return rows

    def _prepare_duplicate_reaudit_preview(self, call: ToolCall) -> ToolOutcome:
        references = self._preview_references(call, "swaps")
        keys = self._references.key_by_swap
        if any(reference not in keys for reference in references):
            raise AssistantRefusal("Use swap references from the approved swaps list.")
        if self._preview_swaps is None:
            raise AssistantRefusal(
                "Preparing the duplicate re-audit preview requires the desktop window."
            )
        preview = self._preview_swaps(tuple(keys[reference] for reference in references))
        return self._prepared_change(
            call, preview, int(preview.document.get("actionable_count") or 0)
        )

    def _prepare_proposals(self, call: ToolCall) -> ToolOutcome:
        reason = _text(call.arguments, "reason", 300)
        if not reason:
            raise AssistantRefusal("Give the reason in one plain sentence.")
        tracks = call.arguments.get("tracks", [])
        albums = call.arguments.get("albums", [])
        if not isinstance(tracks, list) or not isinstance(albums, list):
            raise AssistantRefusal("tracks and albums must be lists of references.")
        paths: list[str] = []
        for album in albums:
            if not isinstance(album, str) or album not in self._references.album_paths:
                raise AssistantRefusal(f"Unknown album reference {album!r}.")
            paths.extend(self._references.album_paths[album])
        paths.extend(self.path_of(track) for track in tracks)
        unique = tuple(dict.fromkeys(paths))
        if not unique:
            raise AssistantRefusal("Name at least one track or album.")
        if len(unique) > MAXIMUM_PROPOSAL_TRACKS:
            raise AssistantRefusal(
                f"That is {len(unique):,} tracks; one request may prepare proposals for at most "
                f"{MAXIMUM_PROPOSAL_TRACKS}. Ask the user to narrow it down."
            )
        if self._proposals is None:
            raise AssistantRefusal("Preparing proposals is not available here.")
        request = ProposalRequest(paths=unique, reason=reason)
        check = self._proposals.check(request)
        if not check.allowed:
            # Nothing is offered: the model is told why, plainly.
            document: dict[str, Any] = {
                "tracks": len(unique),
                "status": "not_offered",
                "message": check.message,
            }
            return ToolOutcome(
                ToolResult(call.call_id, call.name, bounded_json(document), True),
                _ACTIVITY[PROPOSE_TOOL],
            )
        document = {
            "tracks": len(unique),
            "status": "offered_not_started",
            "message": OFFERED_NOT_STARTED,
        }
        if check.message:
            document["note"] = check.message
        return ToolOutcome(
            ToolResult(call.call_id, call.name, bounded_json(document)),
            _ACTIVITY[PROPOSE_TOOL],
            proposal=request,
        )

    # -- privacy ------------------------------------------------------------------------------

    def redacted(self, value: Any) -> Any:
        """``value`` without credentials and internal ids, and without paths unless allowed."""

        if isinstance(value, Mapping):
            clean: dict[str, Any] = {}
            for key, item in value.items():
                name = str(key)
                if is_sensitive_key(name) or name.endswith("_credential_ref"):
                    continue
                if name in _DROPPED_KEYS:
                    continue
                if not self.shows_paths and _looks_like_path(name):
                    continue
                if name == "filename" and not self.shows_names:
                    continue
                if name == "filename" and isinstance(item, str) and not self.shows_paths:
                    clean[name] = _without_paths_in_text(
                        PureWindowsPath(item).name, keep_names=True
                    )
                    continue
                if _is_path_key(name) and isinstance(item, str) and _looks_like_path(item):
                    if name == "path":
                        clean["track"] = self._references.track(item)
                    if self.shows_paths:
                        clean[name] = item
                    elif self.shows_names:
                        path = PureWindowsPath(item)
                        if name == "path":
                            clean["filename"] = path.name
                            clean["folder"] = path.parent.name
                        else:
                            clean[name] = path.name
                    continue
                if _is_paths_key(name) and isinstance(item, list):
                    if name == "paths":
                        clean["tracks"] = [
                            self._references.track(entry)
                            for entry in item
                            if isinstance(entry, str)
                        ]
                    if self.shows_paths:
                        clean[name] = item
                    elif self.shows_names:
                        clean[f"{name}_names"] = [
                            PureWindowsPath(entry).name for entry in item if isinstance(entry, str)
                        ]
                    continue
                clean[name] = self.redacted(item)
            return clean
        if isinstance(value, (list, tuple)):
            return [self.redacted(item) for item in value]
        if isinstance(value, str) and not self.shows_paths:
            return _without_paths_in_text(value, keep_names=self.shows_names)
        return value


def _looks_like_path(value: str) -> bool:
    return _PATH_START.match(value) is not None


def _is_path_key(name: str) -> bool:
    return name in _PATH_KEYS or name.endswith(("_path", "_root", "_folder", "_directory"))


def _is_paths_key(name: str) -> bool:
    return name == "paths" or name.endswith("_paths")


def bounded_json(document: Any, limit: int = MAXIMUM_RESULT_CHARACTERS) -> str:
    """``document`` as compact JSON of at most ``limit`` characters.

    When it is longer, the longest list is cut (repeatedly) and a note says how many items were
    left out, so the model knows to page or narrow the question.
    """

    text = json.dumps(document, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(text) <= limit:
        return text
    working = json.loads(text)
    left_out = 0
    for _ in range(64):
        target = _longest_list(working)
        if target is None or len(target) <= 1:
            break
        keep = max(1, len(target) // 2)
        left_out += len(target) - keep
        del target[keep:]
        if isinstance(working, dict):
            working["note"] = (
                f"{left_out:,} items were left out to keep this short; ask for fewer rows or "
                "use offset."
            )
        text = json.dumps(working, ensure_ascii=False, separators=(",", ":"))
        if len(text) <= limit:
            return text
    return json.dumps(
        {"note": "The result was too large to send; ask a narrower question or fewer rows."}
    )


def _longest_list(value: Any) -> list[Any] | None:
    best: list[Any] | None = None

    def visit(node: Any) -> None:
        nonlocal best
        if isinstance(node, list):
            if best is None or len(json.dumps(node)) > len(json.dumps(best)):
                best = node
            for item in node:
                visit(item)
        elif isinstance(node, dict):
            for item in node.values():
                visit(item)

    visit(value)
    return best


__all__ = [
    "ASSISTANT_READ_OPERATIONS",
    "MAXIMUM_PROPOSAL_TRACKS",
    "OFFERED_NOT_STARTED",
    "PROPOSE_TOOL",
    "TOOL_NAMES",
    "TOOL_SPECS",
    "AssistantContext",
    "AssistantRefusal",
    "AssistantToolbox",
    "ContextTrack",
    "ProposalCheck",
    "ProposalOutcome",
    "ProposalRequest",
    "ProposalSink",
    "ResultLink",
    "ToolOutcome",
    "bounded_json",
]
