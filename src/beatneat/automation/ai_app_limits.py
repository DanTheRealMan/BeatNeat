"""What a connected AI app may do while "Let them apply changes too" is off (0.8.67).

An app may look at the library and prepare changes. Applying, approving, deciding and changing
settings are refused, whichever way the app asks: a typed tool, ``operation_call`` or a background
run. The list is closed: an operation that isn't named here, and any new one that writes, is
refused until someone decides about it (tests/unit/automation/test_ai_app_limits.py).

This limits BeatNeat's own tools. An app that may run programs on this computer has other ways to
reach the files and the local HTTP server, as any program of the same person has.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextvars import ContextVar
from functools import cache
from typing import Any, Final

REFUSED_CODE: Final = "ai_apps_look_and_prepare"
_SWITCH: Final = (
    'until the person turns on "Let them apply changes too" in BeatNeat\'s Settings > '
    "AI providers > AI apps."
)
REFUSED: Final = (
    "Connected AI apps may look at the library and prepare changes, but not do this, " + _SWITCH
)
REFUSED_RUN: Final = "Connected AI apps may control only the runs they started, " + _SWITCH

# Every call of a connected app runs inside this mark, so a run that starts through the generic
# call is recorded as the app's run too.
AI_APP_CALL: Final[ContextVar[bool]] = ContextVar("mp3_cleaner_ai_app_call", default=False)

# They write BeatNeat's own records and no file, decision or setting: scans, measurements,
# research and previews that are stored.
PREPARES: Final[frozenset[str]] = frozenset(
    {
        "artwork.artist_images.preview",
        "audio.trim.dismiss",
        "audio.trim.find",
        "history.recovery_attention.keep_album_move.preview",
        "library.accuracy_report.run",
        "library.audio_quality.analyze",
        "library.audio_quality.missing",
        "library.checkup.run",
        "library.convert_formats.preview",
        "library.cover_facts.read",
        "library.cover_facts.start",
        "library.decode_verify.audit",
        "library.decode_verify.check",
        "library.deep_research",
        "library.duplicates.plex_facts.refresh",
        "library.duplicates.reaudit.propose",
        "library.evidence_confidence.refit.preview",
        "library.evidence_confidence.refresh",
        "library.fingerprint",
        "library.fingerprint.missing",
        "library.genres.read",
        "library.identify",
        "library.integrity_audit",
        "library.integrity_recheck.run",
        "library.jobs.resume",
        "library.leveling.measure",
        "library.leveling.preview",
        "library.sound.check",
        "library.sound.preview",
        "library.split_album.find",
        "library.split_album.preview",
        "library.lossy_origin.audit",
        "library.lyrics.batch.lookup",
        "library.lyrics.batch.preview",
        "library.lyrics.local.preview",
        "library.mood.batch.measure",
        "library.mood.batch.preview",
        "library.mood.preview",
        "library.musicbrainz_recheck.start",
        "library.playlists.arrange.preview",
        "library.moved_folder.compare",
        "library.playlists.export.preview",
        "library.playlists.check.start",
        "library.plugins.run",
        "library.process",
        "library.provider_retries.run_due",
        "library.rename.batch.preview",
        "library.scan",
        "library.statistics.snapshots.take",
        "library.tags.batch.preview",
        "library.tags.release.preview",
        "library.tags.custom.index",
        "library.tags.import.preview",
        "library.tags.names.preview",
        "library.tags.preview",
        "library.tags.track_list.preview",
        "library.tags.album_details.preview",
        "library.tempo_key.batch.measure",
        "library.tempo_key.batch.preview",
        "library.tempo_key.preview",
        "media_servers.kodi.clean.preview",
        "media_servers.kodi.covers.preview",
        "media_servers.waiting.preview",
        "plex.nfo.preview",
        "plex.playlists.m3u.preview",
        "plex.playlists.recipes.delete.preview",
        "plex.playlists.recipes.preview",
        "plex.playlists.repeats.prepare",
        "plex.playlists.repeats.verify.preview",
        "plex.playlists.tags.read",
        "plex.plays.read",
        "review.acoustid_contribution.preview",
        # A matching recording can refresh Library facts. Only a person can
        # accept a different recording or one that cannot be compared.
        "review.album.apply.preview",
        "review.apply.bulk_preview",
        "review.apply.preview",
        "review.letters.preview",
        "review.lyrics.preview",
        "review.original_albums.recheck",
        "review.proposal_quality.recheck",
    }
)
# They only take back what the person allowed, so BeatNeat does less by itself. Anybody may.
TAKES_BACK: Final[frozenset[str]] = frozenset({"library.intake.permission.withdraw"})
# They leave the library alone, so the catalog calls them read-only, but they write a file where
# the caller says, plan work for the next start (a newer SQLite is staged for it) or reach out to a
# computer the caller names. Starting or cancelling an AcoustID approval also changes
# the session that can store a credential. Polling already has a system effect.
NOT_JUST_LOOKING: Final[frozenset[str]] = frozenset(
    {
        "library.export",
        "library.manifest.export",
        "library.saved_views.export",
        "maintenance.database.backup",
        "maintenance.database.compact",
        "maintenance.smb_check",
        "settings.acoustid.link.start",
        "settings.acoustid.link.cancel",
        "settings.profile.export",
        "system.sqlite_update_check",
    }
)
# They look, and write a file only when the caller names one with this argument.
WRITES_WHERE_NAMED: Final[Mapping[str, str]] = {"artwork.generated.render": "output_path"}
# The choice itself. No connected app may make it, also not one that may apply changes: only the
# person does, in Settings or setup.
THE_CHOICE: Final = "settings.ai_apps.update"
REFUSED_CHOICE: Final = (
    "Only the person can change what connected AI apps may do, in BeatNeat's Settings > "
    "AI providers > AI apps."
)
_SUBMIT: Final = "operations.runs.submit"
_OWN_RUNS: Final[frozenset[str]] = frozenset(
    {
        "operations.runs.cancel",
        "operations.runs.pause",
        "operations.runs.resume",
        "operations.runs.stop",
    }
)


@cache
def allowed_while_off() -> frozenset[str]:
    """The operations a connected app may call without the person's permission to apply."""

    from beatneat.automation.service import capability_effects

    looks = {name for name, effect in capability_effects().items() if effect == "read-only"}
    return frozenset((looks - NOT_JUST_LOOKING) | PREPARES | TAKES_BACK)


def looks_or_prepares(operation: object, arguments: object) -> bool:
    """Whether this call is one a connected app may always make."""

    if not isinstance(operation, str) or operation not in allowed_while_off():
        return False
    file_argument = WRITES_WHERE_NAMED.get(operation)
    if file_argument is None or arguments is None:
        return True
    return isinstance(arguments, Mapping) and arguments.get(file_argument) is None


def folder_refusal(operation: object, arguments: object) -> str | None:
    """The person alone can rule out a disconnected drive, also for a queued change."""

    if operation == _SUBMIT and isinstance(arguments, Mapping):
        operation, arguments = arguments.get("operation"), arguments.get("arguments")
    if (
        isinstance(operation, str)
        and operation.strip()
        in ("library.moved_folder.takeover.preview", "library.moved_folder.takeover.execute")
        and isinstance(arguments, Mapping)
        and arguments.get("old_folder_is_gone")
    ):
        from beatneat.ui.messages_moved_folder import MOVED_PERSON_ONLY

        return MOVED_PERSON_ONLY.text
    return None


def makes_the_choice(operation: object, arguments: object) -> bool:
    """Whether this call, or the run it would start, changes what connected apps may do."""

    if operation == _SUBMIT and isinstance(arguments, Mapping):
        operation = arguments.get("operation")
    return isinstance(operation, str) and operation.strip() == THE_CHOICE


def refusal(
    operation: str | None,
    arguments: object,
    run_of: Callable[[str], tuple[str, str] | None],
) -> str | None:
    """Why the app may not call this now, or ``None``.

    ``run_of``: a run's operation and the transport that started it, ``None`` for an unknown run
    (the operation itself then answers that there is none).
    """

    if looks_or_prepares(operation, arguments):
        return None
    values: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    if operation == _SUBMIT:
        asked = looks_or_prepares(values.get("operation"), values.get("arguments"))
        return None if asked else REFUSED
    if operation in _OWN_RUNS:
        run_id = values.get("run_id")
        if not isinstance(run_id, str):
            return REFUSED_RUN
        run = run_of(run_id)
        if run is None:
            return None
        started, transport = run
        return None if transport == "mcp" and started in allowed_while_off() else REFUSED_RUN
    return REFUSED


__all__ = [
    "AI_APP_CALL",
    "NOT_JUST_LOOKING",
    "PREPARES",
    "REFUSED",
    "REFUSED_CHOICE",
    "REFUSED_CODE",
    "REFUSED_RUN",
    "TAKES_BACK",
    "THE_CHOICE",
    "WRITES_WHERE_NAMED",
    "allowed_while_off",
    "folder_refusal",
    "looks_or_prepares",
    "makes_the_choice",
    "refusal",
]
