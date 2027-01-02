"""What a desktop can ask a different version of its automation writer to do."""

from __future__ import annotations

import re
from typing import Final

from beatneat import __version__

DESKTOP_VERSION_HEADER: Final = "X-BeatNeat-Desktop-Version"

# 0.9.10: the tools whose window names a run itself, before it sends the request, as Review does
# (``/v1/desktop/review/requests/{request_id}``). So a lost answer is asked for by that name, and
# never taken from another window's run with the same arguments.
DESKTOP_TOOL_REQUESTS: Final = frozenset(
    {"audio.repair_files.preview", "audio.repair_files.execute", "audio.repair_files.undo"}
)

# A generic POST can be a read. Keep known data queries available without granting
# future operations, confirmations, exports, or server controls permission by default.
# Even submitting a read as a run records it, so submission is never on this list.
COMPATIBLE_READS: Final = frozenset(
    {
        "system.status",
        "system.activity",
        "system.capabilities",
        "system.media_formats",
        "system.update_status",
        "system.sqlite_status",
        "system.plugins.list",
        "system.plugins.get",
        "system.plugins.journal",
        "operations.runs.list",
        "operations.runs.get",
        "library.inventory.list",
        "library.selection.summary",
        "library.inventory.get",
        "library.roots.list",
        "library.pipeline.summary",
        "library.jobs.list",
        "library.checkup.summary",
        "library.saved_views.list",
        "library.saved_views.read",
        "library.albums.list",
        "library.albums.why_split",
        "library.convert_formats.runs",
        "library.convert_lossless.history",
        "library.tags.inspect",
        "library.rename.batch.items",
        "library.tags.batch.items",
        "library.mood.help",
        "library.tempo_key.batch.results",
        "library.tempo_key.batch.writes",
        "library.mood.batch.results",
        "library.mood.readings",
        "library.mood.batch.writes",
        "library.changed_files.preview",
        "library.changed_files.results",
        "library.changed_files.undo.preview",
        "library.cover_facts.status",
        "library.decode_verify.findings",
        "library.provider_retries.status",
        "library.play.status",
        "library.intake.list",
        "library.intake.folders.list",
        "library.unreadable.list",
        "library.playlists.check.status",
        "library.playlists.catch_up.list",
        "library.playlists.list",
        "library.playlists.read",
        "library.playlists.arrange.changes",
        "library.playlists.export.targets",
        "library.playlists.copies.list",
        "library.moved_folder.find",
        "library.moved_folder.status",
        "library.moved_folder.songs",
        "library.plugins.results",
        "library.musicbrainz_recheck.status",
        "library.lossy_origin.list",
        "audio.trim.findings",
        "library.cover_facts.summary",
        "library.deep_research.deferred",
        "library.ai_research_report.list",
        "library.cover_reading.list",
        "library.ai_evidence.spend",
        "library.mp2_in_mp3.journal",
        "library.riff_wrapped_mp3.journal",
        "library.tranche.get",
        "library.tranche.list",
        "library.tranche.accuracy",
        "library.unsupported_audio.list",
        "library.statistics.snapshots.list",
        "library.statistics.snapshots.get",
        "library.statistics.trend",
        "library.artist_names.overrides.list",
        "library.artist_names.authority.list",
        "library.artist_names.journal",
        "library.accuracy_report.latest",
        "library.accuracy_report.history",
        "library.content_speech.status",
        "library.duplicates.exclusions.list",
        "library.duplicates.user_data.journal",
        "library.duplicates.reaudit.proposals",
        "audio.lossless_repairs.journal",
        "review.recognition.get",
        "review.release_corroboration.get",
        "review.queue.list",
        "review.queue.page",
        "review.damaged_sources.list",
        "review.dossier.get",
        "review.candidates.list",
        "review.why.get",
        "review.decisions.list",
        "review.mood.get",
        "review.mood.list",
        "duplicates.groups.list",
        "artwork.cover_retries.list",
        "history.list",
        "history.activity",
        "history.activity.detail",
        "history.recent_changes",
        "history.recovery_attention",
        "settings.get",
        "settings.presets",
        "settings.profile.named.list",
        "plex.status",
        "plex.plays.status",
        "plex.playlists.recipes.list",
        "plex.playlists.repeats.history",
        "plex.misfiled.list",
        "plex.regroup.journal",
        "plex.various_artists_splits.journal",
        "plex.posters.repair.journal",
        "plex.album_duplicates.journal",
        "plex.artists.journal",
        "plex.artists.agent_mismatch.journal",
        "plex.playlists.carry.list",
        "plex.renames.user_data.list",
        "plex.playlists.duplicate_removals.journal",
        "artwork.cover_upgrades.list",
        "media_servers.waiting",
        "media_servers.jriver.playlists.journal",
        "maintenance.cache.status",
        "maintenance.backups.status",
    }
)


def _release(value: str) -> tuple[int, ...] | None:
    if not re.fullmatch(r"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}", value):
        return None
    return tuple(int(part) for part in value.split("."))


def version_refusal(peer: object, *, from_desktop: bool = False) -> str:
    """Only repeat trusted phrases. A missing version predates the pairing check."""
    if peer == __version__:
        return ""
    remote = _release(peer) if isinstance(peer, str) else None
    local = _release(__version__)
    if peer is None or (remote and local and remote < local):
        desktop_older = from_desktop
    elif remote and local and remote > local:
        desktop_older = not from_desktop
    else:
        desktop_older = None
    if desktop_older is None:
        reason = "The desktop and background server versions do not match."
    else:
        reason = (
            "The desktop is too old for this background server."
            if desktop_older
            else "The background server is too old for this desktop."
        )
    return (
        f"{reason} Close the desktop and stop the server. "
        "Update both together, then start them again."
    )
