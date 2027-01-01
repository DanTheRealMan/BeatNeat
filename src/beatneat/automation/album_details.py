"""Copy album details (0.9.8): ``library.tags.album_details.preview`` and ``.execute``.

The person picks one song whose album details are right and other songs to give them to, and
ticks the fields: album, album artist, date, genre, label (the ``publisher`` tag), disc number,
disc and track totals, and the cover.

* **preview** (writes no file): reads the ticked fields from the song to copy from as it is on
  disk now. A field that is empty there is skipped (``skipped_fields``), never cleared on the
  other songs. The tags are previewed by the tag editor's own preview (old and new values, field
  policies, exact source identities, backups); one refused song refuses the whole copy, as in the
  tag editor. The cover is the front picture of the song to copy from, made for each song's
  format as the write makes it (decoded within the safe size, reduced to the largest cover size,
  converted where the format needs it): each song shows its current picture's size and the size
  written; a song that already carries that picture is unchanged. The write's own refusals
  come here as refused songs: a format that holds no cover (WebM), a picture that does not
  decode, the cover field policy and a cut-short last frame (the copy never trims one). One
  ``confirmation_id`` binds the tag
  preview, the picture (its SHA-256 and the file it comes from, size and time), every song the
  cover goes to (size and time) and the cover write settings. It is kept for 20 minutes and used
  once.
* **execute** (writes media): spends the confirmation once, checks the cover's file still holds
  the bound picture and the cover settings are unchanged, writes the tags through the tag editor's
  transaction (one Undo: ``library.tags.undo``), then the cover through the artwork transaction
  (backup kept, ``artwork.undo``), one plan per container format. A song the cover goes to must
  still be the file the tag write left (or, without a tag change, the previewed file). The result
  names both Undo operations and their order (``undo_order``: the covers first, newest first,
  then the tags, since the covers were written over the tagged files). When a cover is not
  written, the result says so (``partly_written``, with how many covers were written of how many
  planned and why) and every Undo of what was written stays available.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from beatneat.application.album_artwork_cohort import AlbumArtworkCohort
from beatneat.application.artwork_mutation import ArtworkMutationError, ArtworkProvenance
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.cover_fact_reader import read_front_picture
from beatneat.application.field_policies import cover_write_lock
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import keep_artist_list_version
from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.plex_poster_state import image_size
from beatneat.audio.formats import media_format_for_path
from beatneat.audio.tag_editor import read_editable_tags
from beatneat.automation.serialization import document
from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack, _require_record
from beatneat.db.repositories import InventoryRepository, ProviderCacheRepository, RootRepository
from beatneat.domain.album_details import AlbumDetailsPreviewRequest
from beatneat.domain.tag_editor import SetTag
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.local_artwork import embedded_artwork_url

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

ALBUM_DETAILS_PREVIEW: Final = "library.tags.album_details.preview"
ALBUM_DETAILS_EXECUTE: Final = "library.tags.album_details.execute"
_PROVIDER: Final = "album-details-previews"
_EXPIRES: Final = timedelta(minutes=20)
_STALE: Final = (
    "This Copy album details preview expired or was already used. Preview the copy again."
)
PROVIDER_NAME: Final = "Copy album details"
CONTEXT_PREFIX: Final = "album-details:"


def _write_settings(settings: Any) -> dict[str, Any]:
    return {
        "artwork_selection": settings.artwork_selection,
        "artwork_replacement": settings.artwork_replacement,
        "artwork_scope": settings.artwork_scope,
        "embed_artwork": bool(settings.embed_artwork),
        "backup_directory": str(settings.backup_directory or ""),
        "artwork_max_dimension": int(settings.artwork_max_dimension or 0),
        "field_policy_cover": str(settings.field_policy_cover),
        "fill_missing_song_artists": bool(settings.fill_missing_song_artists),
    }


def _require_cover_settings(settings: Any) -> None:
    if not settings.embed_artwork:
        raise ValueError(
            "Turn on artwork embedding in Settings > Covers and art > Writing covers to copy "
            "a cover."
        )
    if not settings.backup_directory:
        raise ValueError(
            "Choose a backup directory in Settings > Backups and recovery > Backups and Undo first."
        )


def _identity(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return int(stat.st_size), int(stat.st_mtime_ns)


def _picture(path: Path) -> tuple[bytes, str] | None:
    """The front picture the cover facts read (bytes and type), or None."""

    try:
        found = read_front_picture(path)
    except OSError:
        raise
    except Exception as exc:  # any reader failure: the picture cannot be used
        raise ValueError(f"The cover of {path.name} cannot be read.") from exc
    if found is None:
        return None
    return bytes(found.data), str(found.mime_type)


def _facts(data: bytes) -> dict[str, Any]:
    width, height = image_size(data) or (0, 0)
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "width": int(width),
        "height": int(height),
        "size_bytes": len(data),
    }


def _written_cover(
    service: AutomationService,
    cache: dict[str, bytes | ValueError],
    data: bytes,
    mime: str,
    path: Path,
    settings: Any,
) -> bytes:
    """The cover bytes the artwork write embeds in this file's format (or why it cannot)."""

    from beatneat.automation.service import _embedded_artwork

    media = media_format_for_path(path)
    if media is not None and not media.artwork_mime_types:
        raise ValueError(f"{media.label} files cannot hold a cover.")
    key = "" if media is None else media.key
    if key not in cache:
        try:
            cache[key] = _embedded_artwork(
                data, mime, settings.artwork_max_dimension, source_path=path
            ).data
        except ValueError as exc:
            cache[key] = exc
    found = cache[key]
    if isinstance(found, ValueError):
        raise found
    return found


def _label(field: str) -> str:
    return "label" if field == "publisher" else field.replace("_", " ")


def preview_album_details(
    service: AutomationService, request: AlbumDetailsPreviewRequest
) -> dict[str, Any]:
    """Read the source's fields and preview them on the other songs (see the module)."""

    fields = tuple(dict.fromkeys(request.fields))
    tag_fields = tuple(field for field in fields if field != "cover")
    # The tag editor's rules apply to every copy: the Library writer, Tag editor on, the limit.
    settings = TagEditorOperations(service)._settings("album_details", len(request.tracks))
    if "cover" in fields:
        _require_cover_settings(settings)
    ids = [request.source.inventory_id, *(track.inventory_id for track in request.tracks)]
    with service.session_factory() as session:
        records = InventoryRepository(session).get_by_ids(ids)
        roots = RootRepository(session).list_roots()
    source = _require_record(records.get(request.source.inventory_id), request.source.path)
    if containing_mutation_root(source.path, roots, settings) is None:
        raise ValueError("The song to copy from is outside the available Library folders.")
    if _identity(source.path) != (source.size_bytes, source.modified_time_ns):
        raise ValueError("The song to copy from changed since scanning. Rescan it first.")
    current = read_editable_tags(source.path)
    values: dict[str, tuple[str, ...]] = {}
    skipped: list[dict[str, str]] = []
    for field in tag_fields:
        found = tuple(value for value in current.get(field, ()) if value.strip())
        if found:
            values[field] = found
        else:
            skipped.append(
                {"field": field, "reason": f"The song to copy from has no {_label(field)}."}
            )
    picture = _picture(source.path) if "cover" in fields else None
    if "cover" in fields and picture is None:
        skipped.append({"field": "cover", "reason": "The song to copy from has no cover."})

    tag_preview: dict[str, Any] = {
        "status": "no_changes",
        "write_count": 0,
        "items": [],
        "refusals": [],
        "unchanged": [],
    }
    if values:
        actions = tuple(
            SetTag(field=field, value=found[0] if len(found) == 1 else found)
            for field, found in values.items()
        )
        tag_preview = TagEditorOperations(service).preview_tracks(
            [
                TagEditTrack(inventory_id=track.inventory_id, path=track.path, actions=actions)
                for track in request.tracks
            ],
            source="album_details",
            navidrome_write_now=request.navidrome_write_now,
        )

    cover: dict[str, Any] | None = None
    cover_rows: list[dict[str, Any]] = []
    if picture is not None:
        data, mime = picture
        unchanged: list[dict[str, Any]] = []
        refusals: list[dict[str, Any]] = []
        # The cover each container receives, made as the write makes it (decoded, within the
        # safe size, reduced to the largest cover size, converted where the format needs it).
        embedded: dict[str, bytes | ValueError] = {}
        for track in request.tracks:
            row: dict[str, Any] = {"inventory_id": track.inventory_id, "path": track.path}
            try:
                record = _require_record(records.get(track.inventory_id), track.path)
                if containing_mutation_root(record.path, roots, settings) is None:
                    raise ValueError("The song is outside the available Library folders.")
                identity = _identity(record.path)
                if identity is None or identity != (record.size_bytes, record.modified_time_ns):
                    raise ValueError("The song changed since scanning. Rescan it first.")
                written = _written_cover(service, embedded, data, mime, record.path, settings)
                existing = _picture(record.path)
                if existing is not None and existing[0] in (data, written):
                    unchanged.append(row)
                    continue
                from beatneat.db.artwork_execution_repository import require_cover_pin

                with service.session_factory() as session:
                    require_cover_pin(session, record.path, hashlib.sha256(written).hexdigest())
                if lock := cover_write_lock(settings.field_policy_cover, record.path, strong=True):
                    raise ValueError(lock)
                # The write never trims a cut-short last frame: refuse here, as it would.
                service._refuse_artwork_source_repair(record.path)
            except (OSError, ValueError) as exc:
                refusals.append({**row, "reason": str(exc)})
                continue
            cover_rows.append(
                {
                    **row,
                    "before": None if existing is None else _facts(existing[0]),
                    "after": _facts(written),
                    "size_bytes": identity[0],
                    "modified_time_ns": identity[1],
                }
            )
        album_key = json.dumps([current.get("album_artist"), current.get("album")])
        cover = {
            "release_id": "album:" + hashlib.sha256(album_key.encode()).hexdigest(),
            "selection_reason": "manual",
            **_facts(data),
            "mime_type": mime,
            "source_path": str(source.path),
            "items": cover_rows,
            "unchanged": unchanged,
            "refusals": refusals,
        }

    result: dict[str, Any] = {
        **tag_preview,
        "selection_count": len(request.tracks),
        "fields": list(fields),
        "source": {
            "inventory_id": source.id,
            "path": str(source.path),
            "values": {field: list(found) for field, found in values.items()},
        },
        "skipped_fields": skipped,
        "cover": cover,
    }
    result.pop("confirmation_id", None)
    result.pop("expires_at", None)
    refused = tag_preview["status"] == "refused" or bool(cover and cover["refusals"])
    if refused or (tag_preview["status"] != "ready" and not cover_rows):
        result["status"] = "refused" if refused else "no_changes"
        return result
    if cover_rows:
        backup = settings_backup_root(settings)
        if backup is None:
            raise ValueError("Choose a recovery folder in Settings before copying a cover.")
        tag_bytes = 0
        for item in tag_preview["items"]:
            tagged = records.get(int(item["inventory_id"]))
            tag_bytes += 0 if tagged is None else tagged.size_bytes
        capacity = service._recovery_capacity(
            backup,
            planned_file_count=len(cover_rows) + len(tag_preview["items"]),
            planned_bytes=sum(row["size_bytes"] for row in cover_rows) + tag_bytes,
            reserve=False,
        )
        service._require_recovery_capacity(capacity)
    now = datetime.now(UTC)
    expires = now + _EXPIRES
    payload: dict[str, Any] = {
        "nonce": uuid4().hex,
        "tags": tag_preview.get("confirmation_id"),
        "tag_ids": sorted(int(item["inventory_id"]) for item in tag_preview["items"]),
        "navidrome_write_now": request.navidrome_write_now,
        "cover": None,
    }
    if cover_rows and picture is not None:
        payload["cover"] = {
            "selection_reason": "manual",
            "release_id": cover["release_id"] if cover else "",
            "source": [source.id, str(source.path), source.size_bytes, source.modified_time_ns],
            "sha256": cover["sha256"] if cover else "",
            "album": (current.get("album") or ("",))[0],
            "album_artist": (current.get("album_artist") or ("",))[0],
            "targets": [
                [row["inventory_id"], row["path"], row["size_bytes"], row["modified_time_ns"]]
                for row in cover_rows
            ],
            "settings": _write_settings(settings),
        }
    confirmation = _digest(payload)
    with service.session_factory.begin() as session:
        ProviderCacheRepository(session).upsert(
            provider=_PROVIDER,
            key=confirmation,
            payload=payload,
            retrieved_at=now,
            expires_at=expires,
        )
    result.update(status="ready", confirmation_id=confirmation, expires_at=expires.isoformat())
    return result


def execute_album_details(
    service: AutomationService, confirmation_id: str, *, navidrome_write_now: bool = False
) -> dict[str, Any]:
    """Write one confirmed copy: tags first, then the cover (see the module)."""

    TagEditorOperations(service)._settings("album_details", 1)
    payload = _claim(service, confirmation_id)
    if bool(payload.get("navidrome_write_now")) is not navidrome_write_now:
        raise ValueError(_STALE)
    cover = payload.get("cover")
    data = mime = None
    settings = service._settings()
    if cover is not None:
        if _write_settings(settings) != cover["settings"]:
            raise ValueError(
                "The cover write settings changed since the preview (artwork embedding, the "
                "backup directory, the largest cover size or the cover field policy). Preview "
                "the copy again."
            )
        _require_cover_settings(settings)
        source = Path(cover["source"][1])
        if _identity(source) != (int(cover["source"][2]), int(cover["source"][3])):
            raise ValueError("The song to copy from changed since the preview. Preview again.")
        picture = _picture(source)
        if picture is None or hashlib.sha256(picture[0]).hexdigest() != cover["sha256"]:
            raise ValueError("The cover of the song to copy from changed. Preview again.")
        data, mime = picture
    result: dict[str, Any] = {"status": "written", "tags": None, "cover": None}
    if payload.get("tags"):
        result["tags"] = TagEditorOperations(service).execute(
            str(payload["tags"]), source="album_details", navidrome_write_now=navidrome_write_now
        )
    if cover is not None and data is not None and mime is not None:
        try:
            result["cover"] = _write_cover(
                service, cover, set(payload.get("tag_ids") or ()), data, mime, settings
            )
        except (ArtworkMutationError, OSError, ValueError) as exc:
            if result["tags"] is None:
                raise
            result["status"] = "partly_written"
            result["cover"] = {
                "status": "refused",
                "written": 0,
                "planned": len(cover["targets"]),
                "reason": str(exc),
            }
        else:
            if result["cover"]["failed_paths"]:
                result["status"] = "partly_written"
    covers = list((result["cover"] or {}).get("operation_ids") or [])
    result["operation_ids"] = [
        *([result["tags"]["operation_id"]] if result["tags"] else []),
        *covers,
    ]
    # Undo in this order: the covers were written over the tagged files, so the tag Undo
    # finds its files only once the covers are undone.
    result["undo_order"] = [
        *({"operation": "artwork.undo", "operation_id": key} for key in reversed(covers)),
        *(
            [{"operation": "library.tags.undo", "operation_id": result["tags"]["operation_id"]}]
            if result["tags"]
            else []
        ),
    ]
    return result


def _claim(service: AutomationService, confirmation_id: str) -> Mapping[str, Any]:
    """Spend the confirmation once, inside one write transaction."""

    with service.session_factory.begin() as session:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        cache = ProviderCacheRepository(session)
        record = cache.get(provider=_PROVIDER, key=confirmation_id)
        now = datetime.now(UTC)
        if (
            record is None
            or record.expires_at is None
            or record.expires_at.astimezone(UTC) <= now
            or _digest(record.payload) != confirmation_id
        ):
            raise ValueError(_STALE)
        payload = dict(record.payload)
        cache.upsert(
            provider=_PROVIDER,
            key=confirmation_id,
            payload=payload,
            retrieved_at=now,
            expires_at=now,
        )
    return payload


def _write_cover(
    service: AutomationService,
    cover: Mapping[str, Any],
    tag_ids: set[int],
    data: bytes,
    mime: str,
    settings: Any,
) -> dict[str, Any]:
    targets = [(int(row[0]), Path(row[1]), int(row[2]), int(row[3])) for row in cover["targets"]]
    with service.session_factory() as session:
        records = InventoryRepository(session).get_by_ids([key for key, *_ in targets])
    for key, path, size, modified in targets:
        record = records.get(key)
        current = _identity(path)
        if record is None or record.path != path:
            raise ValueError(f"{path.name} is no longer in the Library. Preview again.")
        expected = (
            (record.size_bytes, record.modified_time_ns) if key in tag_ids else (size, modified)
        )
        if current != expected:
            raise ValueError(f"{path.name} changed since the preview. Preview again.")
    groups: dict[str, list[Path]] = {}
    for _key, path, _size, _modified in targets:
        media = media_format_for_path(path)
        groups.setdefault("" if media is None else media.key, []).append(path)
    receipts: list[dict[str, Any]] = []
    failed: list[str] = []
    reason: str | None = None
    in_doubt = False  # 0.9.9: the reason then stays the one that names the changed file
    for paths in groups.values():
        plan = _cover_plan(service, cover, paths, data, mime, settings)
        try:
            written = service._execute_confirmed_artwork_plan(
                replace(plan, backup_retained=True),
                synchronize_plex=False,
                allow_source_repair=False,
                retain_backup=True,
            )
        except (ArtworkMutationError, OSError, ValueError) as exc:
            failed.extend(str(path) for path in paths)
            reason = reason if in_doubt else str(exc)
            in_doubt = in_doubt or bool(getattr(exc, "recovery_paths", ()))
            continue
        receipts.extend(item for item in written.get("receipts", []) if isinstance(item, dict))
        if written.get("failed_paths"):
            failed.extend(str(path) for path in written["failed_paths"])
            if written.get("recovery_paths") and not in_doubt:
                reason, in_doubt = None, True
            reason = reason or str(written.get("partial_failure") or "")
    if not receipts:
        raise ValueError(reason or "The cover could not be written.")
    if failed and not reason:
        reason = f"{len(failed)} songs could not take the cover."
    operations = [str(item["operation_id"]) for item in receipts]
    return {
        "status": "partly_written" if failed else "written",
        "written": len(receipts),
        "planned": len(targets),
        "release_id": cover["release_id"],
        "selection_reason": cover["selection_reason"],
        "written_paths": [str(item.get("source_path")) for item in receipts],
        "failed_paths": failed,
        **({"reason": reason} if reason else {}),
        "operation_ids": operations,
        "undo": {"operation": "artwork.undo", "operation_ids": operations},
    }


def _cover_plan(
    service: AutomationService,
    cover: Mapping[str, Any],
    paths: Sequence[Path],
    data: bytes,
    mime: str,
    settings: Any,
) -> Any:
    """The artwork transaction's plan for these songs: the picture of the song copied from
    (provider ``local``, its embedded-picture reference), bound to the songs as they are now."""

    from beatneat.automation.service import _ArtworkPlan, _embedded_artwork

    targets = tuple(paths)
    source = Path(cover["source"][1])
    url = embedded_artwork_url(source)
    image_id = int.from_bytes(hashlib.sha256(url.encode()).digest()[:7], "big") + 1
    context_id = (
        CONTEXT_PREFIX + hashlib.sha256(f"{source}\x1f{cover['sha256']}".encode()).hexdigest()[:40]
    )
    image = CoverArtImage(
        image_id=image_id,
        image_url=url,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f"Copied from {source.name}",
        provider_key="local",
        provider_name=PROVIDER_NAME,
        provider_url=source.absolute().as_uri(),
    )
    candidate = ArtworkCandidate(image=image, thumbnail=None)
    discovery = ArtworkDiscovery(
        release=None, candidates=(candidate,), context_id=context_id, sources=(PROVIDER_NAME,)
    )
    artwork = _embedded_artwork(data, mime, settings.artwork_max_dimension, source_path=targets[0])
    provenance = ArtworkProvenance(
        provider_key="local",
        provider_name=PROVIDER_NAME,
        candidate_id=str(image_id),
        context_id=context_id,
        release_id=cover["release_id"],
        selection_reason=cover["selection_reason"],
        expected_url=url,
        final_url=url,
        payload_sha256=hashlib.sha256(artwork.data).hexdigest(),
        provider_url=source.absolute().as_uri(),
    )
    cohort = AlbumArtworkCohort(
        album=str(cover.get("album") or ""),
        artist=str(cover.get("album_artist") or ""),
        paths=targets,
        candidate_id=context_id,
        shareable=True,
        scope_reason=(
            "Copy album details: the cover of the song the person copied from, on the songs "
            "they chose."
        ),
    )
    identities = tuple(capture_source_identity(path) for path in targets)
    width, height = image_size(artwork.data) or (0, 0)
    keep_version = any(keep_artist_list_version(path, settings) for path in targets)
    plan_document: dict[str, Any] = {
        "operation": ALBUM_DETAILS_EXECUTE,
        "context_id": context_id,
        "source": str(source),
        "payload_sha256": provenance.payload_sha256,
        "cohort": [
            {"path": str(identity.path), "identity": document(identity)} for identity in identities
        ],
        "backup_directory": settings.backup_directory,
    }
    if keep_version:
        plan_document["keep_artist_list_version"] = True
    plan_id = hashlib.sha256(
        json.dumps(plan_document, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return _ArtworkPlan(
        plan_id=plan_id,
        source=targets[0],
        review_candidate_id=context_id,
        discovery=discovery,
        candidate=candidate,
        artwork=artwork,
        provenance=provenance,
        backup_directory=Path(settings.backup_directory).expanduser().resolve(strict=False),
        selected_width=int(width),
        selected_height=int(height),
        cohort=cohort,
        source_identities=identities,
        keep_artist_list_version=keep_version,
        scope="exact",
        artwork_selection=settings.artwork_selection,
        artwork_replacement=settings.artwork_replacement,
        artwork_scope=settings.artwork_scope,
        cover_only=True,
        strong_cover_evidence=True,
    )


def _digest(payload: Mapping[str, Any]) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


__all__ = [
    "ALBUM_DETAILS_EXECUTE",
    "ALBUM_DETAILS_PREVIEW",
    "execute_album_details",
    "preview_album_details",
]
