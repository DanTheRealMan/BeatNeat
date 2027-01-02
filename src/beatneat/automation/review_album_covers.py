"""Compose standing cover decisions for one displayed Library album. Never approve or apply."""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from beatneat.application.cover_fact_reader import read_front_picture
from beatneat.application.mixed_covers import cover_decisions
from beatneat.automation.reviewer_decision_operations import (
    _persist_decision,
    _require_unchanged_since_scan,
)
from beatneat.automation.standing_decision_contract import (
    MAX_STANDING_BATCH,
    StandingBatchPreview,
    StandingBatchRecord,
    StandingBatchTrack,
)
from beatneat.db.models import InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.providers.artwork import validate_artwork_bytes
from beatneat.providers.reviewer_artwork import read_reviewer_image_file

if TYPE_CHECKING:
    from beatneat.application.artwork_service import ArtworkCandidate
    from beatneat.automation.service import AutomationService


class Picture(Protocol):
    @property
    def source(self) -> str: ...
    @property
    def path(self) -> str: ...
    @property
    def sha256(self) -> str: ...
    @property
    def context_id(self) -> str: ...
    @property
    def candidate(self) -> ArtworkCandidate | None: ...


def songs_by_path(album: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    rows = [s for group in album["covers"] for s in group["songs"]]
    rows.extend(album["without_picture"])
    return {s["path"]: s for s in rows}


def _pin(
    service: AutomationService,
    album: Mapping[str, Any],
    choice: Picture,
    search_path: Path | None,
) -> dict[str, Any]:
    digest = choice.sha256
    if choice.source == "file":
        read_reviewer_image_file(Path(choice.path), expected_sha256=digest)
        return {"image_path": choice.path, "sha256": digest}
    if choice.source == "url":
        return {"image_url": choice.path, "sha256": digest}
    if choice.source == "discovered":
        from beatneat.application.provider_runtime import create_artwork_discovery_service

        settings = service._settings()
        if (
            not settings.online_lookup_enabled
            or search_path is None
            or str(search_path) not in songs_by_path(album)
        ):
            raise ValueError("Unavailable search")
        found = service.remembered_artwork_discovery(search_path, choice.context_id)
        candidate = choice.candidate
        if (
            found is None
            or candidate is None
            or candidate not in found.candidates
            or not candidate.thumbnail
            or sha256(candidate.thumbnail.data).hexdigest() != digest
        ):
            raise ValueError("Expired search")
        client = create_artwork_discovery_service(service.session_factory, settings)
        original = client.fetch_full_resolution(found, candidate)
        return {
            "image_url": candidate.image.image_url,
            "provider_key": candidate.image.provider_key,
            "sha256": sha256(original.data).hexdigest(),
        }

    store = service._reviewed_cover_store()
    if store is None:
        raise ValueError("Cover storage disabled")
    if choice.source == "album":
        if not any(
            c["source_path"] == choice.path and c["sha256"] == digest for c in album["covers"]
        ):
            raise ValueError("Wrong source")
        front = read_front_picture(choice.path)
        if front is None or sha256(front.data).hexdigest() != digest:
            raise ValueError("Changed donor")
        image = validate_artwork_bytes(
            url=Path(choice.path).as_uri(), content_type=front.mime_type, data=front.data
        )
        store.put(image, pins=(digest,))
    elif choice.source != "store":
        raise ValueError("Unknown source")

    stored = store.for_pin(digest)
    if stored is None or stored.sha256 != digest:
        raise ValueError("Missing original")
    # Store objects have no suffix. The standing decision contract accepts a named
    # JPEG or PNG only. Keep an immutable, verified local source beside the objects.
    suffix = {"image/jpeg": ".jpg", "image/png": ".png"}.get(stored.image.content_type)
    if suffix is None:
        raise ValueError("Unsupported format")
    path = store.root / (digest + suffix)
    try:
        with path.open("xb") as stream:
            stream.write(stored.image.data)
    except FileExistsError:
        pass
    read_reviewer_image_file(path, expected_sha256=digest)
    return {"image_path": str(path), "sha256": digest}


def save_album_choice(
    service: AutomationService,
    album: Mapping[str, Any],
    choice: Picture | None,
    targets: tuple[str, ...],
    included: tuple[str, ...],
    *,
    search_path: Path | None = None,
    note: str = "Album cover",
) -> None:
    """Bind the whole displayed scope, including omissions, and commit all or none."""
    songs = songs_by_path(album)
    if (
        not album["complete"]
        or len(songs) != album["tracks"]
        or not 0 < len(targets) <= MAX_STANDING_BATCH
        or len(set(targets)) != len(targets)
        or len(set(included)) != len(included)
        or not set(included) <= set(targets)
    ):
        raise ValueError("Incomplete selection")
    already = {
        s["path"]
        for c in album["covers"]
        if choice and c["sha256"] == choice.sha256
        for s in c["songs"]
    }
    expected = {
        path
        for path, song in songs.items()
        if path not in already
        and not song["reviewed"]
        and (not song["kept"] or (choice is not None and path in included))
        and song["status"] in ("picture", "no_picture")
    }
    if expected != set(targets) or any(not songs[p]["kept"] for p in included):
        raise ValueError("Wrong targets")
    if service.album_covers(key=album["key"]) != album:
        raise ValueError("Album changed")
    cover = _pin(service, album, choice, search_path) if choice else {"keep_current": True}
    ops = service._reviewer_decisions()
    tracks = []
    others = []
    with service.session_factory() as session:
        reviews = IdentificationReviewRepository(session)
        for path in targets:
            item = reviews.get_queue_item(Path(path))
            if item is None:
                others.append(path)
            else:
                tracks.append(
                    StandingBatchTrack(
                        path=Path(path),
                        inventory_id=songs[path]["record_id"],
                        candidate_id=item.top_candidate_id,
                    )
                )
    batch = None
    if tracks:
        preview = service.preview_standing_decision_batch(
            StandingBatchPreview(kind="cover", tracks=tracks, note=note, cover=cover)
        )
        batch = StandingBatchRecord(
            kind="cover",
            tracks=tracks,
            note=note,
            cover=cover,
            selection_id=preview["selection_id"],
            scope_id=preview["scope_id"],
        )
    with service.session_factory.begin() as session:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        if service.album_covers(key=album["key"]) != album:
            raise ValueError("Album changed")
        ids = [songs[path]["record_id"] for path in targets]
        reviewed, kept = cover_decisions(session, ids)
        if reviewed or kept != {songs[p]["record_id"] for p in included}:
            raise ValueError("Decision changed")
        if batch:
            ops.record_batch(batch, _session=session)
        # Songs outside Review have no proposal to seal. Use the single-record
        # operation's validation and persistence inside the very same transaction.
        if others:
            validated = ops._validated_cover(Path(others[0]), cover)
            values = {"cover": validated}
            reference = ops._cover_reference(validated)
            if reference is not None:
                values["cover_reference"] = reference
            for path in others:
                inventory = session.get(InventoryRecordModel, songs[path]["record_id"])
                if (
                    inventory is None
                    or inventory.path != path
                    or inventory.status == "unavailable"
                    or IdentificationReviewRepository(session).get_queue_item(Path(path))
                    is not None
                ):
                    raise ValueError("Song changed")
                _require_unchanged_since_scan(inventory)
                _persist_decision(
                    session,
                    inventory,
                    kind="cover",
                    note=note,
                    values=values,
                    release_id=None,
                    recording_id=None,
                )
