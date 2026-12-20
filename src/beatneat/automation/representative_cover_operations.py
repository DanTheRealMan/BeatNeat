"""Representative covers and the cover size rule on every automation interface (0.7.86).

Two rules:

* For tracks for which no cover exists, a function looks up an image that is representative of the
  song title, album or artist. ``artwork.discover_representative`` returns ranked representative
  candidates (the act's own album closest in time, a picture of the act, a free-licensed image of
  what the words name, a generated text cover), each marked ``representative: true`` with its kind,
  source, licence and attribution, pin target, perceptual hash and pixel size. With a path the
  discovery is remembered for the unchanged file (context ``representative:...``), so a reviewed pin
  by ``provider_key`` and ``image_id`` (``artwork.cover_only``, Full Auto ``artwork_choices``, a
  tranche cover pin) finds it. Nothing is written.
* Below the 300 px minimum, smaller album art is allowed when there is no other option, rather
  than no album art; otherwise higher resolution and quality are always preferred. The writers of
  reviewed covers take the largest rendition of the same image (``larger_rendition``) and decide
  a cover under ``reviewed_cover_min_pixels`` by ``reviewed_cover_below_minimum``
  (``size_decision``).

A representative cover, and a reviewed cover embedded under the preferred minimum, is marked in
the artwork journal (``cover_marker``). ``artwork.cover_upgrades.list`` lists the files whose
current cover is such a write; ``artwork.cover_upgrades.check`` searches their albums again
(the values discovery of ``artwork.discover``) and reports any original front found, with the
pin a reviewer writes through ``artwork.cover_only``. Neither writes anything.

The work is here rather than in ``service.py``; the service keeps thin delegating methods.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from beatneat.application import discovery_completeness
from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
    is_front_cover,
)
from beatneat.application.cover_renditions import larger_renditions
from beatneat.application.provider_runtime import shared_provider_circuit_status
from beatneat.application.representative_artwork import (
    GENERATED_TEXT_CHOICES,
    RepresentativeArtworkService,
    RepresentativeCandidate,
    RepresentativeDiscovery,
    RepresentativeQuery,
)
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.reviewed_cover_evidence import FailedRenditions
from beatneat.automation.serialization import jsonable
from beatneat.db.cover_marker_repository import MAX_MARKED_COVERS, marked_cover_commits
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.domain.representative_cover import (
    CONTEXT_PREFIX,
    KIND_LABELS,
    REPRESENTATIVE_KINDS,
    marker_reason,
    representative_kind_of,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.http import ProviderHttpError, ProviderResponseError

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_VALUE_FIELDS: Final = ("title", "artist", "album", "album_artist", "date")


def _keywords(raw: object) -> tuple[str, ...]:
    """0.7.96 part B: a call's keyword-image queries (1-4 texts of at most 200
    characters), which replace the title's words and the setting's overrides."""

    if raw is None:
        return ()
    if (
        isinstance(raw, str)
        or not isinstance(raw, Sequence)
        or not 1 <= len(raw) <= 4
        or any(not isinstance(item, str) or not item.strip() or len(item) > 200 for item in raw)
    ):
        raise ValueError("keywords are 1-4 texts of at most 200 characters.")
    return tuple(" ".join(item.split()) for item in raw)


_DATE = re.compile(r"\d{4}(?:-\d{2}(?:-\d{2})?)?")
_MAX_UPGRADE_CHECKS: Final = 64
_UPGRADE_LANES: Final = 2
_MAX_RENDITION_ATTEMPTS: Final = 3
# 0.7.94 (part A): the remembered failure of an address too large or unsafe to decode (the
# words of artwork_service._rendition_failure, so a reviewed fetch reports it alike).
TOO_LARGE_RENDITION: Final = "larger than the image size limit"
REPRESENTATIVE_PIN_GUIDANCE: Final = (
    "These are representative images that can stand in for the release's front cover. "
    "Inspect the image and pin its exact identity before previewing a write. The journal "
    "identifies a representative cover so a later cover check can search for an original. "
    "Full Auto embeds an image only when the Representative covers in Full Auto setting "
    "allows it. Keep a Wikimedia image's attribution with the file when its licence "
    "requires it."
)
_UPGRADE_GUIDANCE: Final = (
    "These tracks carry a representative cover or a reviewed cover below the preferred "
    "minimum. Check for original covers again. Inspect an original front cover before "
    "confirming a write with its saved cover selection. The selection is remembered for "
    "12 hours."
)


def _service_helpers() -> Any:
    # Imported lazily: service.py imports this module inside its delegating methods.
    from beatneat.automation import service as service_module

    return service_module


def _absolute(path: Path) -> Path:
    return Path(path).expanduser().absolute()


def parse_representative_values(raw: object) -> dict[str, str] | None:
    """A reviewer's texts to represent: title, artist, album, album_artist, date (each optional)."""

    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError(
            "reviewer_values is an object: title, artist, album, album_artist and date, each "
            "optional (at least one of title, artist, album and album_artist)."
        )
    unknown = sorted(set(raw) - set(_VALUE_FIELDS))
    if unknown:
        raise ValueError(f"reviewer_values does not take {', '.join(unknown)}.")
    values: dict[str, str] = {}
    for name in _VALUE_FIELDS:
        value = raw.get(name)
        if value is None:
            continue
        if not isinstance(value, str) or len(value) > 500 or "\x00" in value:
            raise ValueError(f"reviewer_values {name} must be text of at most 500 characters.")
        clean = " ".join(value.split())
        if clean:
            values[name] = clean
    if "date" in values and _DATE.fullmatch(values["date"]) is None:
        raise ValueError("reviewer_values date is YYYY, YYYY-MM or YYYY-MM-DD.")
    if not any(values.get(name) for name in ("title", "artist", "album", "album_artist")):
        raise ValueError(
            "reviewer_values names at least one of title, artist, album and album_artist."
        )
    return values


def parse_kinds(raw: object) -> tuple[str, ...] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = [item.strip() for item in raw.split(",") if item.strip()]
    if not isinstance(raw, (list, tuple)) or not raw or len(raw) > len(REPRESENTATIVE_KINDS):
        raise ValueError(
            "kinds lists representative cover kinds: " + ", ".join(REPRESENTATIVE_KINDS)
        )
    kinds: list[str] = []
    for item in raw:
        if not isinstance(item, str) or item not in REPRESENTATIVE_KINDS:
            raise ValueError(
                "kinds lists representative cover kinds: " + ", ".join(REPRESENTATIVE_KINDS)
            )
        if item not in kinds:
            kinds.append(item)
    return tuple(kinds)


class RepresentativeCoverOperations:
    """Representative cover discovery, the size rule and the cover-upgrade path (0.7.86)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- artwork.discover_representative -------------------------------------------------------

    def discover(
        self,
        path: Path | None,
        *,
        reviewer_values: Mapping[str, Any] | None = None,
        kinds: Sequence[str] | None = None,
        generated_text: str | None = None,
        keywords: Sequence[str] | None = None,
        content_class: str | None = None,
    ) -> dict[str, Any]:
        from beatneat.domain import content_class as cc

        values = parse_representative_values(reviewer_values)
        chosen = parse_kinds(kinds)
        text = self._generated_text(generated_text)
        searched = _keywords(keywords)
        if content_class is not None and content_class not in cc.CONTENT_CLASSES:
            raise ValueError(f"content_class is one of {list(cc.CONTENT_CLASSES)}.")
        if path is None and values is None:
            raise ValueError(
                "Choose the file, enter the words the cover should represent, or do both."
            )
        source = None if path is None else _absolute(path)
        tags: dict[str, str] = {}
        settings = self._service._settings()
        if source is not None:
            with self._service.session_factory() as session:
                record = InventoryRepository(session).get_by_path(source)
            if record is None:
                raise ValueError(f"Unknown inventory path: {source}")
            if content_class is None and settings.content_class_detection != "off":
                # 0.7.96 part B: the file's class by its names (no audio read):
                # a show, film or brand weighs same-name music acts.
                classified = cc.classify(
                    cc.ContentFacts(
                        path=str(source),
                        title=record.title,
                        artist=record.artist,
                        album=record.album,
                        album_artist=record.album_artist,
                        genre=record.genre,
                        date=record.date,
                        duration_seconds=record.duration_seconds,
                    ),
                    personal_detection=False,
                )
                content_class = classified.content_class
            tags = {
                name: str(value)
                for name, value in (
                    ("title", record.title),
                    ("artist", record.artist),
                    ("album", record.album),
                    ("album_artist", record.album_artist),
                    ("date", record.date or (str(record.year) if record.year else None)),
                )
                if value
            }
        merged = {**tags, **(values or {})}
        if merged.get("date") and _DATE.fullmatch(merged["date"]) is None:
            merged.pop("date")
        query = RepresentativeQuery(
            title=merged.get("title"),
            artist=merged.get("artist"),
            album=merged.get("album"),
            album_artist=merged.get("album_artist"),
            date=merged.get("date"),
            generated_text=text,
            reviewer_fields=frozenset(values or ()),
            keywords=searched,
            content_class=None if content_class == "music" else content_class,
        )
        discovery = self.representative_service().discover(query, kinds=chosen)
        context_id = discovery.context_id
        if source is not None:
            self._service._remember_artwork_discovery(
                source, context_id, discovery.artwork_discovery()
            )
        result = self.document(discovery)
        result["path"] = None if source is None else str(source)
        result["remembered_for_file"] = source is not None
        result["content_class"] = content_class
        result["keywords_searched"] = list(searched) or None
        return result

    def _generated_text(self, raw: object) -> str:
        """``generated_text`` of a call, else ``representative_generated_cover_text`` (0.7.90
        part B)."""

        if raw is None:
            return str(self._service._settings().representative_generated_cover_text)
        if not isinstance(raw, str) or raw not in GENERATED_TEXT_CHOICES:
            raise ValueError("generated_text is one of " + ", ".join(GENERATED_TEXT_CHOICES) + ".")
        return raw

    def representative_service(self) -> RepresentativeArtworkService:
        factory = getattr(self._service, "_representative_artwork_factory", None)
        if factory is not None:
            return cast(RepresentativeArtworkService, factory())
        from beatneat.application.provider_runtime import (
            create_representative_artwork_service,
        )

        return create_representative_artwork_service(
            self._service.session_factory, self._service._settings()
        )

    def document(self, discovery: RepresentativeDiscovery) -> dict[str, Any]:
        helpers = _service_helpers()
        settings = self._service._settings()
        minimum = settings.reviewed_cover_min_pixels
        for item in discovery.candidates:
            if item.candidate.thumbnail is not None:
                # 0.7.92: a pin of this preview's SHA-256 is checked against its picture later,
                # even when its provider re-encodes it (reviewed_cover_reencoded_pin).
                self._service._remember_pin_fingerprint(
                    item.candidate.thumbnail.data, item.candidate
                )
        candidates = [
            self._candidate_document(rank, item, minimum, helpers)
            for rank, item in enumerate(discovery.candidates, start=1)
        ]
        return {
            "representative": True,
            "context_id": discovery.context_id,
            "values": discovery.query.document(),
            # 0.7.90 (part B): what a generated text cover of this discovery shows.
            "generated_text": discovery.query.generated_text,
            "act": discovery.query.act,
            "keywords": discovery.keywords.document(),
            "kinds": list(discovery.kinds),
            "candidates": candidates,
            "count": len(candidates),
            "kind_counts": {
                kind: sum(1 for item in discovery.candidates if item.kind == kind)
                for kind in discovery.kinds
            },
            "source_outcomes": [jsonable(outcome) for outcome in discovery.source_outcomes],
            # 0.7.96 part C: whether every source was searched (MusicBrainz or Wikidata
            # may answer HTTP 503).
            **discovery_completeness.of_outcomes(
                discovery.source_outcomes, shared_provider_circuit_status()
            ),
            "elapsed_seconds": discovery.elapsed_seconds,
            "preferred_minimum": minimum,
            "license_filter": settings.representative_cover_license,
            "full_auto_representative_covers": settings.full_auto_representative_covers,
            # 0.7.95 (ruling ck): tie-in covers rank after every other candidate.
            "tie_in_policy": settings.representative_cover_tie_in,
            "pin_guidance": REPRESENTATIVE_PIN_GUIDANCE,
        }

    @staticmethod
    def _candidate_document(
        rank: int, item: RepresentativeCandidate, minimum: int, helpers: Any
    ) -> dict[str, Any]:
        candidate = item.candidate
        image = candidate.image
        preview = candidate.thumbnail
        perceptual_hash = (
            None if preview is None else helpers._artwork_perceptual_hash(preview.data)
        )
        facts = helpers._artwork_pin_target(candidate, perceptual_hash, minimum)
        target = dict(facts["pin_target"])
        target["representative"] = True
        target["representative_kind"] = item.kind
        short = item.short_side
        entry: dict[str, Any] = {
            "rank": rank,
            "representative": True,
            "representative_kind": item.kind,
            "kind_label": KIND_LABELS.get(item.kind, item.kind),
            "source": item.source,
            "provider_key": image.provider_key,
            "provider_name": image.provider_name,
            "image_id": image.image_id,
            "image_url": image.image_url,
            "provider_url": image.provider_url,
            "title": item.title,
            "year": item.year,
            "reason": item.reason,
            "query": item.query,
            "license": item.license_document(),
            "attribution": item.attribution,
            "generated": item.generated,
            "carries_song": item.carries_song,
            # 0.7.95 (ruling ck): why the cover is a film or TV tie-in (None: it is not).
            "tie_in": item.tie_in,
            "same_title": item.same_title,
            "width": None if preview is None else preview.width,
            "height": None if preview is None else preview.height,
            "short_side": short,
            "below_preferred_size": (None if short is None or minimum <= 0 else short < minimum),
            "sha256": None if preview is None else hashlib.sha256(preview.data).hexdigest(),
            "perceptual_hash": perceptual_hash,
            "pin_target": target,
            "preview_is_thumbnail": facts["preview_is_thumbnail"],
        }
        if "preview_note" in facts:
            entry["preview_note"] = facts["preview_note"]
        return entry

    # -- Full Auto's automatic_when_none -------------------------------------------------------

    def automatic_candidate(self, source: Path, record: Any) -> RepresentativeCandidate | None:
        """The first representative candidate for a track Full Auto writes without a cover."""

        values = {
            "title": getattr(record, "title", None),
            "artist": getattr(record, "artist", None),
            "album": getattr(record, "album", None),
            "album_artist": getattr(record, "album_artist", None),
            "date": getattr(record, "date", None),
        }
        clean = {key: value for key, value in values.items() if isinstance(value, str) and value}
        if clean.get("date") and _DATE.fullmatch(clean["date"]) is None:
            clean.pop("date")
        try:
            query = RepresentativeQuery(
                title=clean.get("title"),
                artist=clean.get("artist"),
                album=clean.get("album"),
                album_artist=clean.get("album_artist"),
                date=clean.get("date"),
                generated_text=self._generated_text(None),
                allow_show_posters=False,
            )
        except ValueError:
            return None
        discovery = self.representative_service().discover(query)
        if not discovery.candidates:
            return None
        self._service._remember_artwork_discovery(
            source, discovery.context_id, discovery.artwork_discovery()
        )
        return discovery.candidates[0]

    # -- the size rule -------------------------------------------------------------------------

    def larger_rendition(
        self,
        processor_factory: Callable[[], ArtworkDiscoveryService],
        candidate: ArtworkCandidate,
        payload: ArtworkImageBytes,
    ) -> ArtworkImageBytes | None:
        """A larger rendition of the same image than ``payload``, or None (0.7.86).

        The sibling addresses of the pinned rendition (``application/cover_renditions``) are
        fetched largest first; the first that decodes larger and is the same image by its
        perceptual hash (the reviewed-cover tolerance) is returned under the candidate's address.

        0.7.94 (part A, ``reviewed_cover_caa_large_original`` = ``pinned_rendition``): an address
        too large or unsafe to decode (Journey's Escape, a 26.5 MB original) is remembered with
        the failed renditions (``FailedRenditions``) and not downloaded again for each row while
        it is remembered; the reviewed fetch of that original then asks for its renditions first.
        """

        helpers = _service_helpers()
        provider_key = candidate.image.provider_key
        urls = list(
            dict.fromkeys(
                (
                    *larger_renditions(provider_key, payload.final_url or payload.url),
                    *larger_renditions(provider_key, candidate.image.image_url),
                )
            )
        )
        if not urls:
            return None
        reference = helpers._artwork_perceptual_hash(payload.data)
        if reference is None:
            return None
        try:
            processor = processor_factory()
        except (ValueError, RuntimeError, OSError):
            return None
        fetch_rendition = getattr(processor, "fetch_rendition", None)
        if fetch_rendition is None:
            return None
        current = min(payload.width, payload.height)
        remembered = self._remembered_too_large()
        failed = remembered.current() if remembered is not None else {}
        for url in urls[:_MAX_RENDITION_ATTEMPTS]:
            if failed.get(url) == TOO_LARGE_RENDITION:
                continue
            try:
                fetched = cast(ArtworkImageBytes, fetch_rendition(provider_key, url))
            except ProviderResponseError as exc:
                if remembered is not None and "exceeded" in str(exc).casefold():
                    remembered.record(url, TOO_LARGE_RENDITION)
                continue
            except (ProviderHttpError, RuntimeError, OSError, ValueError):
                continue
            if min(fetched.width, fetched.height) <= current:
                continue
            fingerprint = helpers._artwork_perceptual_hash(fetched.data)
            if (
                fingerprint is None
                or helpers._perceptual_hash_distance(reference, fingerprint)
                > helpers._REVIEWED_ARTWORK_PIXEL_TOLERANCE
            ):
                continue
            return replace(
                fetched, url=candidate.image.image_url, final_url=fetched.final_url or url
            )
        return None

    def _remembered_too_large(self) -> FailedRenditions | None:
        """The failed renditions this process remembers, when a too-large original is to be
        remembered (``reviewed_cover_caa_large_original`` = ``pinned_rendition``, 0.7.94)."""

        service = self._service
        remembered = getattr(service, "_failed_renditions", None)
        if not isinstance(remembered, FailedRenditions):
            return None
        settings = getattr(service, "_settings", None)
        if settings is None or settings().reviewed_cover_caa_large_original != "pinned_rendition":
            return None
        return remembered

    def size_decision(
        self,
        *,
        source: Path,
        payload: ArtworkImageBytes,
        candidate: ArtworkCandidate,
        discovery: ArtworkDiscovery | None,
        allow_small: bool,
    ) -> tuple[dict[str, int] | None, Exception | None]:
        """(the below-preferred-size facts, the refusal) of a reviewed cover (0.7.86).

        At or above ``reviewed_cover_min_pixels`` (or with no minimum): ``(None, None)``. Under
        it, by ``reviewed_cover_below_minimum``: ``refuse`` refuses (0.7.83); ``always_allow``
        embeds; ``allow_when_no_larger`` (default) embeds when the pin says ``allow_small`` or
        no other acceptable front at or above the minimum was offered for the file (its
        discoveries this process remembers), else refuses and names the larger alternatives.
        """

        helpers = _service_helpers()
        settings = self._service._settings()
        minimum = settings.reviewed_cover_min_pixels
        if minimum <= 0 or min(payload.width, payload.height) >= minimum:
            return None, None
        facts = {"width": payload.width, "height": payload.height, "preferred_minimum": minimum}
        rule = settings.reviewed_cover_below_minimum
        url = candidate.image.image_url
        if rule == "refuse":
            return None, helpers._ReviewedCoverTooSmall(payload.width, payload.height, minimum, url)
        if rule == "always_allow" or allow_small:
            return facts, None
        alternatives = self.larger_alternatives(source, candidate, discovery, payload, minimum)
        if alternatives:
            return None, helpers._ReviewedCoverTooSmall(
                payload.width, payload.height, minimum, url, alternatives=alternatives
            )
        return facts, None

    def larger_alternatives(
        self,
        source: Path,
        candidate: ArtworkCandidate,
        discovery: ArtworkDiscovery | None,
        payload: ArtworkImageBytes,
        minimum: int,
    ) -> list[dict[str, Any]]:
        """Acceptable fronts at or above ``minimum`` offered for this file, other than the pin.

        An original pin counts the fronts of the file's remembered discoveries (not another act's
        album, not a store graphic, not representative); a representative pin counts the
        representative images of its own kind. The same image at another provider counts too.
        """

        helpers = _service_helpers()
        image = candidate.image
        pinned_kind = representative_kind_of(image.types, image.provider_key, image.image_url)
        pinned_hash = helpers._artwork_perceptual_hash(payload.data)
        discoveries: list[ArtworkDiscovery] = [] if discovery is None else [discovery]
        normalized = normalize_path(_absolute(source))
        now = time.monotonic()
        service = self._service
        with service._artwork_discovery_cache_lock:
            discoveries.extend(
                entry.discovery
                for key, entry in service._artwork_discovery_cache.items()
                if key[0] == normalized and entry.expires_at > now
            )
        discoveries.extend(
            entry.discovery
            for key, entry in service._current_artwork_offers().items()
            if key[0] == normalized
        )
        found: dict[tuple[str, int], dict[str, Any]] = {}
        for item in (
            other for found_discovery in discoveries for other in found_discovery.candidates
        ):
            other = item.image
            if (other.provider_key, other.image_id) == (image.provider_key, image.image_id):
                continue
            kind = representative_kind_of(other.types, other.provider_key, other.image_url)
            if pinned_kind is None:
                if (
                    kind is not None
                    or not is_front_cover(other)
                    or item.another_act
                    or item.non_original is not None
                ):
                    continue
            elif kind != pinned_kind:
                continue
            short = _known_short_side(item)
            if short is None or short < minimum:
                continue
            same_image = False
            if pinned_hash is not None and item.thumbnail is not None:
                other_hash = helpers._artwork_perceptual_hash(item.thumbnail.data)
                same_image = (
                    other_hash is not None
                    and helpers._perceptual_hash_distance(pinned_hash, other_hash)
                    <= helpers._REVIEWED_ARTWORK_PIXEL_TOLERANCE
                )
            found.setdefault(
                (other.provider_key, other.image_id),
                {
                    "provider_key": other.provider_key,
                    "image_id": other.image_id,
                    "image_url": other.image_url,
                    "short_side": short,
                    "same_image": same_image,
                },
            )
        return sorted(found.values(), key=lambda entry: -int(entry["short_side"]))[:5]

    # -- artwork.cover_upgrades.* --------------------------------------------------------------

    def list_upgrades(
        self, paths: Sequence[Path] | None = None, *, limit: int = 500, verify_files: bool = True
    ) -> dict[str, Any]:
        if isinstance(limit, bool) or not 1 <= limit <= MAX_MARKED_COVERS:
            raise ValueError(f"limit is 1-{MAX_MARKED_COVERS}.")
        wanted = None if paths is None else [str(_absolute(path)) for path in paths]
        with self._service.session_factory() as session:
            # 0.8.13 (part X): each marked cover counts at its file's current path (the journal's
            # path followed through the file's renames and moves); one read of the records.
            commits = marked_cover_commits(session, paths=wanted, limit=limit)
            repository = InventoryRepository(session)
            by_id = repository.get_by_ids(
                [item.inventory_record_id for item in commits if item.inventory_record_id]
            )
            records = {
                item.operation_id: by_id.get(item.inventory_record_id or 0) for item in commits
            }
        # 0.7.90 (part A, ruling as): a reviewed cover that is only small is not wrong, so it is
        # no upgrade candidate under reviewed_cover_replace_on=wrong_or_missing (a
        # representative cover stands in for a missing original and still is).
        small_wanted = self._service._settings().reviewed_cover_replace_on != "wrong_or_missing"
        entries: list[dict[str, Any]] = []
        for commit in commits:
            record = records.get(commit.operation_id)
            if record is not None and record.status == "unavailable":
                record = None  # the file was removed since: not in the inventory any more
            marker = commit.marker
            embedded: bool | None = None
            if verify_files:
                embedded = _embedded_sha256(Path(commit.source_path)) == commit.payload_sha256
            entries.append(
                {
                    "path": commit.source_path,
                    "journal_path": commit.journal_path or commit.source_path,
                    "followed": commit.followed,
                    "inventory_record_id": commit.inventory_record_id,
                    "operation_id": commit.operation_id,
                    "committed_at": commit.committed_at.isoformat(),
                    "reason": marker_reason(marker),
                    "representative": bool(marker.get("representative")),
                    "representative_kind": marker.get("representative_kind"),
                    "below_preferred_size": marker.get("below_preferred_size"),
                    "allow_small": bool(marker.get("allow_small")),
                    "upgrade_wanted": bool(marker.get("representative")) or small_wanted,
                    "provider_key": commit.provider_key,
                    "image_url": commit.expected_url,
                    "payload_sha256": commit.payload_sha256,
                    "still_embedded": embedded,
                    "album": None if record is None else record.album,
                    "album_artist": None if record is None else record.album_artist,
                    "artist": None if record is None else record.artist,
                    "title": None if record is None else record.title,
                    "date": None if record is None else (record.date or None),
                    "in_inventory": record is not None,
                }
            )
        return {
            "entries": entries,
            "count": len(entries),
            "representative_count": sum(1 for entry in entries if entry["representative"]),
            "below_preferred_size_count": sum(
                1 for entry in entries if entry["below_preferred_size"] is not None
            ),
            "upgrade_wanted_count": sum(1 for entry in entries if entry["upgrade_wanted"]),
            "followed_count": sum(1 for entry in entries if entry["followed"]),
            "guidance": _UPGRADE_GUIDANCE,
        }

    def check_upgrades(
        self, paths: Sequence[Path] | None = None, *, limit: int = 32
    ) -> dict[str, Any]:
        if isinstance(limit, bool) or not 1 <= limit <= _MAX_UPGRADE_CHECKS:
            raise ValueError(f"limit is 1-{_MAX_UPGRADE_CHECKS}.")
        listed = self.list_upgrades(paths, limit=MAX_MARKED_COVERS if paths else 500)
        targets = [
            entry
            for entry in listed["entries"]
            if entry["still_embedded"] and entry["upgrade_wanted"]
        ][:limit]
        skipped = [
            {
                "path": entry["path"],
                "status": "skipped",
                # 0.7.90 (ruling as): a small reviewed cover is kept, not upgraded.
                "reason": "cover_replaced" if not entry["still_embedded"] else "small_cover_kept",
            }
            for entry in listed["entries"]
            if not entry["still_embedded"] or not entry["upgrade_wanted"]
        ]
        started = time.monotonic()
        with ThreadPoolExecutor(
            max_workers=max(1, min(_UPGRADE_LANES, len(targets))),
            thread_name_prefix="cover-upgrade",
        ) as pool:
            results = list(pool.map(self._check_one, targets))
        found = [item for item in results if item["status"] == "original_found"]
        return {
            "items": results + skipped,
            "checked": len(results),
            "original_found": len(found),
            "none_found": sum(1 for item in results if item["status"] == "none_found"),
            "errors": sum(1 for item in results if item["status"] == "error"),
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "guidance": _UPGRADE_GUIDANCE,
        }

    def _check_one(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        path = Path(str(entry["path"]))
        base: dict[str, Any] = {
            "path": str(path),
            "reason": entry["reason"],
            "representative_kind": entry.get("representative_kind"),
            "below_preferred_size": entry.get("below_preferred_size"),
        }
        album = entry.get("album")
        if not entry.get("in_inventory"):
            return {**base, "status": "skipped", "skip_reason": "not_in_inventory"}
        if not album:
            return {**base, "status": "skipped", "skip_reason": "no_album_to_search"}
        values = {
            name: entry.get(name)
            for name in ("album", "album_artist", "artist", "title", "date")
            if entry.get(name)
        }
        if values.get("date") and _DATE.fullmatch(str(values["date"])) is None:
            values.pop("date")
        try:
            discovery = self._service.discover_artwork(path, None, reviewer_values=values)
        except Exception as exc:  # one file's failure never ends the check
            return {**base, "status": "error", "error": f"{type(exc).__name__}: {exc}"}
        small = entry.get("below_preferred_size")
        minimum = int(self._service._settings().reviewed_cover_min_pixels)
        current_short = (
            min(int(small["width"]), int(small["height"])) if isinstance(small, Mapping) else 0
        )
        originals: list[dict[str, Any]] = []
        for candidate in discovery.get("candidates", []):
            if not isinstance(candidate, Mapping):
                continue
            image = candidate.get("image")
            if not isinstance(image, Mapping):
                continue
            if (
                candidate.get("another_act")
                or candidate.get("non_original")
                or not image.get("front")
                or representative_kind_of(
                    tuple(image.get("types") or ()),
                    str(image.get("provider_key") or ""),
                    str(image.get("image_url") or ""),
                )
                is not None
            ):
                continue
            target = candidate.get("pin_target")
            short = target.get("short_side") if isinstance(target, Mapping) else None
            thumbnail = candidate.get("thumbnail")
            if short is None and isinstance(thumbnail, Mapping):
                width, height = thumbnail.get("width"), thumbnail.get("height")
                if isinstance(width, int) and isinstance(height, int):
                    short = min(width, height)
            if not entry.get("representative") and (
                not isinstance(short, int) or short <= current_short or short < minimum
            ):
                continue
            originals.append({"pin_target": target, "image": dict(image), "short_side": short})
        if not originals:
            return {
                **base,
                "status": "none_found",
                "candidates_offered": len(discovery.get("candidates", [])),
                "context_id": discovery.get("context_id"),
            }
        recommended = discovery.get("recommended_candidate")
        best = originals[0]
        if isinstance(recommended, Mapping):
            image = recommended.get("image")
            for original in originals:
                if (
                    isinstance(image, Mapping)
                    and original["image"].get("image_id") == image.get("image_id")
                    and original["image"].get("provider_key") == image.get("provider_key")
                ):
                    best = original
                    break
        return {
            **base,
            "status": "original_found",
            "context_id": discovery.get("context_id"),
            "best": best,
            "originals": originals[:5],
            "how_to_write": (
                f"Inspect the cover, then preview embedding this choice for the file and "
                f"confirm the preview. Reviewed values: {values}."
            ),
        }


def _known_short_side(candidate: ArtworkCandidate) -> int | None:
    preview = candidate.thumbnail
    preview_short = None if preview is None else min(preview.width, preview.height)
    declared = candidate.image.preferred_thumbnail_dimension or None
    values = [value for value in (preview_short, declared) if value]
    return max(values) if values else None


def _embedded_sha256(path: Path) -> str | None:
    try:
        cover = read_media_embedded_front_cover(path)
    except (OSError, RuntimeError, ValueError):
        return None
    return None if cover is None else hashlib.sha256(cover.data).hexdigest()


def representative_context(context_id: str) -> bool:
    return context_id.startswith(CONTEXT_PREFIX)


def candidate_kind(candidate: ArtworkCandidate) -> str | None:
    image = candidate.image
    return representative_kind_of(image.types, image.provider_key, image.image_url)


def kind_label(kind: str | None) -> str:
    return KIND_LABELS.get(kind or "", "an original cover")


__all__ = [
    "REPRESENTATIVE_PIN_GUIDANCE",
    "RepresentativeCoverOperations",
    "candidate_kind",
    "kind_label",
    "parse_kinds",
    "parse_representative_values",
    "representative_context",
]
