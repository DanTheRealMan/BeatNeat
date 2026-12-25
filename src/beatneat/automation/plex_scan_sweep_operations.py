"""The post-scan sweep (0.7.96, part B; ``plex_post_scan_sweep``).

Example: a dozen or more albums end up attributed to one unrelated artist (Ice MC). Plex's own
log shows the mechanism for a file a tranche had just written: "Skipping hash check, no size
match ... No match for hash." then "Found existing artist by name <rating key>" (Ice MC) and
"[Album] Creating album '<another title>' for artist 'Ice MC'". The tranche's own Plex step
repairs that one, but tracks misfiled by later Plex scans (of a folder or of the whole library)
are checked by no tool step again; untagged FLAC bootlegs show the same at scale (hundreds of
tracks under one artist). ``plex.check.resync`` repairs them afterwards (plex.sync's per-track
edits move a track out of a wrong container, and the emptied wrong albums disappear).

The sweep catches such scans whoever started them. Plex gives a track it adds, or adds again
after a failed hash match, a new rating key, so the sweep keeps a watermark: the highest track
rating key it has checked (one ``app_settings`` document, ``plex-post-scan-sweep-v1``).

* :meth:`PlexScanSweepOperations.preview` (``plex.post_scan_sweep.preview``, read-only) lists
  the tracks Plex created above the watermark (``list_tracks_added_after``), maps them to the
  library's paths, runs ``plex.check`` on them and names the ones to repair: ``misfiled`` and
  ``va_split`` (a re-sync: plex.sync's per-track edits, then the regroup) and ``album_split``
  (the regroup), with the tracks whose tags Plex did not take (``ignored_tags``).
* :meth:`execute` (``plex.post_scan_sweep.execute``, bound by the preview's confirmation)
  repairs them when ``plex_post_scan_sweep`` is ``automatic`` and ``plex_sync_mode`` is
  ``automatic`` (otherwise it reports), then moves the watermark to the newest track it checked
  (only when the listing was complete).
* :meth:`tick` is what the API server's :class:`PlexScanSweepMonitor` runs every
  ``POLL_SECONDS`` while the server holds the writer lease, accepts writes and runs nothing else:
  the first tick records the watermark; later ticks sweep when Plex has created tracks above it.

No media file is touched; Plex is changed only by the re-sync engine and the regroup, which
journal their own changes.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.db.models import AppSettingModel

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

SWEEP_STATE_KEY: Final = "plex-post-scan-sweep-v1"
POLL_SECONDS: Final = 300.0
MAX_SWEEP_TRACKS: Final = 20_000
CHECK_CHUNK: Final = 500
RESYNC_STATUSES: Final = frozenset({"misfiled", "va_split"})
REGROUP_ONLY_STATUSES: Final = frozenset({"album_split"})


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _key(value: object) -> int:
    text = str(value or "")
    return int(text) if text.isascii() and text.isdigit() else 0


class PlexScanSweepOperations:
    """Preview, execute and tick the post-scan sweep (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- state ----------------------------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        with self._service.session_factory() as session:
            model = session.get(AppSettingModel, SWEEP_STATE_KEY)
            raw = None if model is None else model.value
        try:
            document = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            document = {}
        if not isinstance(document, dict) or document.get("schema_version") != 1:
            return {"schema_version": 1}
        return document

    def _save(self, **fields: Any) -> dict[str, Any]:
        document = {**self.state(), **fields, "schema_version": 1}
        with self._service.session_factory() as session:
            model = session.get(AppSettingModel, SWEEP_STATE_KEY)
            if model is None:
                model = AppSettingModel(key=SWEEP_STATE_KEY)
                session.add(model)
            model.value = json.dumps(document, ensure_ascii=False, sort_keys=True)
            model.updated_at = datetime.now(UTC)
            session.commit()
        return document

    def _watermark(self, library_key: str, state: Mapping[str, Any]) -> str | None:
        if str(state.get("library_key") or "") != library_key:
            return None
        value = state.get("watermark")
        return str(value) if _key(value) else None

    # -- preview --------------------------------------------------------------------------------

    def preview(
        self,
        *,
        after_rating_key: str | None = None,
        limit: int = MAX_SWEEP_TRACKS,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """``plex.post_scan_sweep.preview`` (read-only): the tracks Plex created since the last
        sweep (or above ``after_rating_key``), their ``plex.check`` and what the sweep repairs."""

        if not 1 <= limit <= MAX_SWEEP_TRACKS:
            raise ValueError(f"limit is 1-{MAX_SWEEP_TRACKS}.")
        if after_rating_key is not None and not _key(after_rating_key):
            raise ValueError("after_rating_key is a Plex rating key (a decimal number).")
        service = self._service
        settings, client, mapper = service._configured_plex()
        library_key = str(settings.plex_library_key)
        state = self.state()
        watermark = after_rating_key or self._watermark(library_key, state)
        latest = client.latest_track_rating_key(library_key)
        base: dict[str, Any] = {
            "setting": settings.plex_post_scan_sweep,
            "plex_sync_mode": settings.plex_sync_mode,
            "library_key": library_key,
            "watermark": watermark,
            "latest_rating_key": latest,
            "last_sweep_at": state.get("last_sweep_at"),
            "media_changed": False,
        }
        if watermark is None:
            return {
                **base,
                "status": "no_watermark",
                "new_tracks": 0,
                "repair_paths": [],
                "confirmation_id": _confirmation(None, latest, []),
                "note": "The first sweep records the newest track as the watermark; tracks Plex "
                "creates afterwards are checked (after_rating_key sweeps from an older track).",
            }
        listing = client.list_tracks_added_after(
            library_key, after_rating_key=watermark, max_tracks=limit, is_cancelled=is_cancelled
        )
        paths: list[str] = []
        unmapped = 0
        newest = _key(watermark)
        for track in listing.tracks:
            newest = max(newest, _key(track.rating_key))
            local = mapper.to_windows(track.file_path) if track.file_path else None
            if local is None:
                unmapped += 1
                continue
            paths.append(str(local))
        paths = list(dict.fromkeys(paths))
        counts: dict[str, int] = {}
        repair: list[str] = []
        regroup_only: list[str] = []
        ignored: list[str] = []
        errors: list[str] = []
        for start in range(0, len(paths), CHECK_CHUNK):
            if is_cancelled is not None and is_cancelled():
                break
            check = service.plex_check(
                [Path(path) for path in paths[start : start + CHECK_CHUNK]],
                is_cancelled=is_cancelled,
            )
            errors.extend(str(error) for error in check.get("errors") or ())
            ignored.extend(str(entry["path"]) for entry in check.get("ignored_tags") or ())
            for item in check.get("items") or ():
                status = str(item.get("status"))
                counts[status] = counts.get(status, 0) + 1
                path = str(item.get("path") or item.get("requested_path"))
                if status in RESYNC_STATUSES:
                    repair.append(path)
                elif status in REGROUP_ONLY_STATUSES:
                    regroup_only.append(path)
        return {
            **base,
            "status": "checked" if paths else "nothing_new",
            "new_tracks": len(listing.tracks),
            "complete": listing.complete,
            "newest_rating_key": str(newest) if newest else watermark,
            "unmapped_tracks": unmapped,
            "checked": sum(counts.values()),
            "counts": dict(sorted(counts.items())),
            "repair_paths": repair[:5_000],
            "regroup_paths": regroup_only[:5_000],
            "ignored_tags_paths": ignored[:500],
            "errors": errors[:20],
            "confirmation_id": _confirmation(watermark, latest, [*repair, *regroup_only]),
        }

    # -- execute --------------------------------------------------------------------------------

    def execute(
        self,
        *,
        confirmation_id: str | None,
        after_rating_key: str | None = None,
        limit: int = MAX_SWEEP_TRACKS,
        origin: str = "plex.post_scan_sweep.execute",
        preview: Mapping[str, Any] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """``plex.post_scan_sweep.execute``: the preview again (its confirmation must match;
        the monitor passes its own), the repairs ``plex_post_scan_sweep`` allows, the new
        watermark."""

        service = self._service
        current = (
            dict(preview)
            if preview is not None
            else self.preview(
                after_rating_key=after_rating_key, limit=limit, is_cancelled=is_cancelled
            )
        )
        if preview is None and current["confirmation_id"] != confirmation_id:
            raise ValueError("The confirmation does not match the current sweep preview.")
        settings = service._settings()
        library_key = str(current["library_key"])
        if current["status"] == "no_watermark":
            latest = current.get("latest_rating_key")
            self._save(
                library_key=library_key,
                watermark=latest,
                last_sweep_at=_now(),
                last_origin=origin,
                last_summary={"status": "watermark_recorded", "watermark": latest},
            )
            return {**current, "status": "watermark_recorded", "watermark_after": latest}
        repair = list(current.get("repair_paths") or ())
        regroup_paths = list(current.get("regroup_paths") or ())
        automatic = (
            settings.plex_post_scan_sweep == "automatic" and settings.plex_sync_mode == "automatic"
        )
        result: dict[str, Any] = {**current, "mode": "repair" if automatic else "report"}
        if not automatic and (repair or regroup_paths):
            result["report_reason"] = (
                "The check after a Plex scan is set to report only."
                if settings.plex_post_scan_sweep != "automatic"
                else "The Plex sync setting requires a confirmed manual sync."
            )
        if automatic and repair:
            try:
                resync = service._plex_check().resync_paths(
                    repair,
                    fields=None,
                    batch_size=settings.plex_check_resync_batch_size,
                    pause_seconds=settings.plex_check_resync_pause_seconds,
                    verify=True,
                    is_cancelled=is_cancelled,
                )
                result["resync"] = {
                    "status": resync.get("status"),
                    "verification": resync.get("verification"),
                    "held_split_albums": [
                        album
                        for batch in resync["batches"]
                        for album in batch.get("held_split_albums") or ()
                    ],
                }
            except (PlexIntegrationError, ValueError, RuntimeError) as error:
                result["resync_error"] = f"{type(error).__name__}: {error}"[:500]
        if automatic and regroup_paths:
            try:
                result["regroup"] = service._plex_regroup().after_resync(
                    [Path(path) for path in regroup_paths], origin=origin
                )
            except (PlexIntegrationError, ValueError, RuntimeError) as error:
                result["regroup_error"] = f"{type(error).__name__}: {error}"[:500]
        watermark_after = current.get("watermark")
        if current.get("complete", True) and not (
            "resync_error" in result or "regroup_error" in result
        ):
            watermark_after = current.get("newest_rating_key") or watermark_after
        summary = {
            "status": current["status"],
            "mode": result["mode"],
            "new_tracks": current.get("new_tracks"),
            "counts": current.get("counts"),
            "repaired": len(repair) if automatic else 0,
            "reported": 0 if automatic else len(repair) + len(regroup_paths),
            "ignored_tags": len(current.get("ignored_tags_paths") or ()),
        }
        self._save(
            library_key=library_key,
            watermark=watermark_after,
            last_sweep_at=_now(),
            last_origin=origin,
            last_summary=summary,
            last_error=result.get("resync_error") or result.get("regroup_error"),
        )
        result["watermark_after"] = watermark_after
        return result

    # -- the monitor's tick ---------------------------------------------------------------------

    def tick(self) -> dict[str, Any] | None:
        """One decision of the API server's monitor: nothing (sweep off, Plex not set up, the
        server busy or without writes), record the first watermark, or sweep."""

        service = self._service
        settings = service._settings()
        if settings.plex_post_scan_sweep == "off" or not settings.plex_enabled:
            return None
        if not service._may_sweep_plex():
            return None
        try:
            _settings, client, _mapper = service._configured_plex()
            state = self.state()
            library_key = str(settings.plex_library_key)
            watermark = self._watermark(library_key, state)
            latest = client.latest_track_rating_key(library_key)
            if watermark is not None and _key(latest) <= _key(watermark):
                return {"status": "nothing_new", "watermark": watermark}
            preview = self.preview()
            return self.execute(
                confirmation_id=None, origin="plex_post_scan_sweep", preview=preview
            )
        except (PlexIntegrationError, ValueError) as error:
            self._save(last_error=f"{type(error).__name__}: {error}"[:500], last_attempt_at=_now())
            return {"status": "failed", "error": str(error)[:300]}


class PlexScanSweepMonitor:
    """Run :meth:`PlexScanSweepOperations.tick` every ``poll_seconds`` on a daemon thread (the
    API server); a draining server sweeps nothing."""

    def __init__(
        self,
        *,
        tick: Callable[[], Mapping[str, Any] | None],
        paused: Callable[[], bool],
        poll_seconds: float = POLL_SECONDS,
        first_delay_seconds: float = 0.0,
        thread_name: str = "mp3-cleaner-plex-scan-sweep",
    ) -> None:
        self._thread_name = thread_name
        self._tick = tick
        self._paused = paused
        self._poll = max(5.0, float(poll_seconds))
        self._first_delay = max(0.0, float(first_delay_seconds))
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.ticks = 0
        self.last_outcome: str | None = None
        self.started_monotonic: float | None = None

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive() and not self._stop.is_set()

    def start(self) -> None:
        if self._thread is not None:
            return
        self.started_monotonic = time.monotonic()
        self._thread = threading.Thread(target=self._loop, name=self._thread_name, daemon=True)
        self._thread.start()

    def stop(self, *, timeout: float = 5.0) -> bool:
        self._stop.set()
        thread = self._thread
        if thread is None or thread is threading.current_thread():
            return True
        thread.join(max(0.0, timeout))
        return not thread.is_alive()

    def step(self) -> None:
        if self._stop.is_set() or self._paused():
            return
        try:
            outcome = self._tick()
        except Exception as error:  # never let the thread die silently
            self.last_outcome = f"sweep error [{type(error).__name__}]"
            return
        self.ticks += 1
        if outcome is not None:
            self.last_outcome = str(outcome.get("status"))

    def status(self) -> dict[str, Any]:
        return {"running": self.running, "ticks": self.ticks, "last_outcome": self.last_outcome}

    def _loop(self) -> None:
        if self._first_delay > 0 and self._stop.wait(self._first_delay):
            return
        while not self._stop.is_set():
            self.step()
            if self._stop.wait(self._poll):
                return


def _confirmation(watermark: str | None, latest: str | None, paths: Sequence[str]) -> str:
    payload = json.dumps(
        {"watermark": watermark, "latest": latest, "paths": sorted(paths)}, sort_keys=True
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = [
    "MAX_SWEEP_TRACKS",
    "POLL_SECONDS",
    "SWEEP_STATE_KEY",
    "PlexScanSweepMonitor",
    "PlexScanSweepOperations",
]
