"""The built-in Plex check (0.7.82 part B).

Four operations replace external Plex scripts (verify, fix, misfile audit, artist audit, new
artists):

* ``plex.check`` (read-only): each written file (a current path, or a former path the Library's
  path history follows to the file now) is found in Plex by its exact path through
  ``compare_plex`` (cached identities re-read, the new items Plex created, exact-path and
  folder queries, the bounded fallbacks), so the new rating key Plex gave a renamed file is
  found by its path, never chased by title; ``rating_keys`` (the selection's earlier keys) or the
  tool's path-identity cache say which items were re-keyed. A Plex item with several media parts
  is analysed part by part (a stale part of a renamed file, or another existing file sharing the
  item), and a file Plex holds as an extra part of another item is found by a folder query. The
  file's tags and cover are compared with Plex's track (title, artist, album, album artist,
  date), its album container (title, artist, year: ``album_differences``) and the poster
  (perceptual hash, ``plex_check_artwork``). Each file is ``synchronized``, ``different`` (the
  fields), ``not_in_plex``, ``misfiled`` (filed under an artist its tags do not name; a Various
  Artists original by decision is correct under Various Artists), ``va_split`` (0.7.89: a
  Various Artists album's track filed under its track artist or another artist,
  ``plex_various_artists_tag_authority`` enforce) or ``album_split`` (its folder's album held by
  two or more containers); ``not_in_inventory`` when the path is no Library file.
* ``plex.check.resync.preview`` / ``.execute``: the files of the chosen statuses re-synchronized
  through the existing ``plex.sync`` (preview, then execute with its confirmation), in paced
  batches of whole folders (``plex_check_resync_batch_size``, ``plex_check_resync_pause_seconds``,
  at most ``plex_check_resync_max_paths``), then checked again (``plex_check_resync_verify``).
* ``plex.misfiled.audit`` (read-only): files Plex lists under an artist the file's tags do not
  name, for named artists, the artists Plex added since a time, or the whole library.
* ``plex.check.folder`` (read-only): what the tool sees of a folder whose tracks Plex never adds
  back (local files, names, attributes, ``.plexignore``, the library's folders, Plex's items in
  the folder and its siblings, items holding its files as parts or under old names) and what to
  try (a targeted scan of the exact folder, a forced refresh, the scanner log ...).

Nothing here writes media; only ``.resync.execute`` changes Plex, through ``plex.sync``.

0.7.99: a file whose album artist is a joint credit while its MusicBrainz ids name
fewer acts, one of them Plex's artist (example: "Eric Burdon & War - Spill the Wine.m4a"
carries War's id alone, so Plex files the album under "War" after every resync), gets
``id_diagnosis`` ``id_names_one_member`` (``domain/joint_credit_ids``) under
``plex_check_joint_credit_ids``; it is left out of ``resync_paths`` (a resync cannot hold) and,
under ``diagnose_and_offer``, ``joint_credit_ids`` names ``library.joint_credit_ids.preview``.

0.8.0: that "Spill the Wine" was a misdiagnosis: MusicBrainz credits the release to
one artist, War, under the credited name "Eric Burdon & War". Before a joint credit is diagnosed,
the stored id's credit on the file's release, release group and recording is read (cached; online
under ``joint_credit_ids_lookups``, at most ``MAX_CREDIT_LOOKUPS`` per check): a credit naming the
stored id with the album artist as its credited name is ``credited_name``. Under
``plex_check_credited_names`` = ``accept`` (default) the album-artist difference is an accepted
one (``credited_name`` on the item, ``accepted_differences``; ``synchronized`` when nothing else
differs); ``report`` keeps it ``different`` with ``id_diagnosis`` ``credited_name``. Either way
the file is left out of ``resync_paths`` and of ``plex.check.resync.preview`` (a resync would
re-parent the album under the credited name, and Plex's match by the id moves it back), as are
the ``id_names_one_member`` files (``left_out``).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePath, PurePosixPath
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from sqlalchemy import text

from beatneat.application.batch_planning import PlanItem, plan_batches, plan_digest
from beatneat.application.plex_artist_audit import expected_album_artist, read_inventory_index
from beatneat.application.plex_check import (
    DEFAULT_RESYNC_STATUSES,
    MISFILE_REASONS,
    NAME_ISSUE_MESSAGES,
    PART_MESSAGES,
    RESYNC_STATUSES,
    STATUS_MESSAGES,
    STATUSES,
    CheckSettings,
    FolderEvidence,
    PartAnalysis,
    SplitMember,
    album_splits,
    album_titles_match,
    album_unit_key,
    classify,
    fold_name,
    folder_suggestions,
    folder_summary,
    is_generic,
    misfile_verdict,
    name_issues,
    names_related,
    part_analysis,
)
from beatneat.application.plex_integration import (
    PlexAlbum,
    PlexArtist,
    PlexClient,
    PlexIntegrationError,
    PlexTrack,
    PlexTrackMembership,
    normalize_plex_path,
    plex_artist_names_same_identity,
    plex_path_match_key,
    plex_paths_equivalent,
)
from beatneat.application.plex_sync_reply import sync_reply
from beatneat.application.various_artists_decisions import convention_albums
from beatneat.audio.media import is_library_media_path, read_media_compilation_flag
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.automation.batch_failures import BatchFailures, policy_settings
from beatneat.db.inventory_path_history import resolve_inventory_path
from beatneat.db.repositories import normalize_path
from beatneat.domain.audit_currency import effective_integrity_state
from beatneat.domain.joint_credit_ids import clean_ids, credit_acts, joint_acts, same_act
from beatneat.domain.joint_credit_ids import diagnose as diagnose_joint_credit
from beatneat.domain.spelling_splits import is_act_billing
from beatneat.domain.various_artists import is_various_artists_name

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_CHECK_PATHS: Final = 100_000
MAX_DIAGNOSE_FOLDERS: Final = 16
MAX_FOLDER_FILES: Final = 500
MAX_TITLE_QUERIES: Final = 32
MAX_SIBLING_FOLDER_QUERIES: Final = 256
MAX_PART_FOLDER_QUERIES: Final = 128
MAX_AUDIT_LIMIT: Final = 5_000
REPORT_CHUNK: Final = 500
# 0.7.89: compilation flags read per check or audit (only files with an empty album-artist tag
# need one; each is one read-only tag read of the file).
MAX_COMPILATION_READS: Final = 5_000
# 0.7.99: MusicBrainz id reads per check for the joint-credit diagnosis (only files
# whose album artist differs from Plex's as a joint credit of Plex's artist need one).
MAX_JOINT_CREDIT_READS: Final = 5_000
# 0.8.0: online MusicBrainz credit lookups per check for the credited-name check
# (cached answers are always read; past the bound only they are).
MAX_CREDIT_LOOKUPS: Final = 500
# 0.8.0: why a file of the chosen statuses is left out of a resync.
LEFT_OUT_MESSAGES: Final[Mapping[str, str]] = {
    "id_names_one_member": (
        "The album artist is a joint credit whose MusicBrainz IDs name one member. Plex "
        "files the album under that member again after a resync. Preview rewriting the "
        "joint-credit IDs first."
    ),
    "credited_name": (
        "MusicBrainz credits the release to the one artist the file's id names, under the album "
        "artist's name: Plex shows that artist's own name, and a resync would only re-parent the "
        "album until Plex matches it by the id again."
    ),
}
_RESOLVE_CHUNK: Final = 500
_SAMPLE: Final = 20
_ATTRIBUTES: Final[Mapping[int, str]] = {
    0x1: "read_only",
    0x2: "hidden",
    0x4: "system",
    0x100: "temporary",
    0x400: "reparse_point",
    0x1000: "offline",
    0x4000: "encrypted",
}
RESYNC_NOTE: Final = (
    "The repair previews and confirms each batch before synchronizing it with Plex. Plex "
    "locks the fields it changes. Media files stay as they are. Plex first scans the "
    "folders of files it has yet to index."
)


def _absolute(path: Path | str) -> Path:
    return Path(path).expanduser().absolute()


def _cancelled(is_cancelled: Callable[[], bool] | None) -> bool:
    return is_cancelled is not None and is_cancelled()


def _pair(value: object) -> dict[str, Any]:
    if isinstance(value, list | tuple) and len(value) == 2:
        return {"file": value[0], "plex": value[1]}
    return {"file": None, "plex": value}


def _plex_side(difference: object, expected: object) -> object:
    if isinstance(difference, list | tuple) and len(difference) == 2:
        return difference[1]
    return expected


def _attributes(path: Path) -> set[str]:
    try:
        flags = int(getattr(os.stat(path, follow_symlinks=False), "st_file_attributes", 0) or 0)
    except OSError:
        return set()
    found = {name for bit, name in _ATTRIBUTES.items() if flags & bit}
    if os.path.islink(path):
        found.add("reparse_point")
    return found


def left_out_reason(item: Mapping[str, Any]) -> str | None:
    """0.8.0: why a checked file is left out of a resync (None: it is not)."""

    if item.get("credited_name"):
        return "credited_name"
    code = (item.get("id_diagnosis") or {}).get("code")
    return str(code) if code in LEFT_OUT_MESSAGES else None


def compilation_flags(
    paths: Sequence[Path | str],
    *,
    limit: int = MAX_COMPILATION_READS,
    is_cancelled: Callable[[], bool] | None = None,
    reader: Callable[[str], bool | None] = read_media_compilation_flag,
) -> tuple[dict[str, bool], int]:
    """0.7.89: the compilation flag of each file (by normalized path), read-only, at most
    ``limit`` reads; returns the flags and how many were left unread, the files that could not
    be read among them (0.9.9)."""

    found: dict[str, bool] = {}
    failed = 0
    unique = list(dict.fromkeys(str(path) for path in paths))
    for position, path in enumerate(unique):
        if position >= limit or _cancelled(is_cancelled):
            return found, failed + len(unique) - position
        flag = reader(path)
        if flag is None:
            failed += 1
        else:
            found[normalize_path(Path(path))] = bool(flag)
    return found, failed


def _rating_key_map(values: Mapping[str, str] | None) -> dict[str, str]:
    if values is None:
        return {}
    if not isinstance(values, Mapping) or len(values) > MAX_CHECK_PATHS:
        raise ValueError("rating_keys maps at most 100,000 paths to their earlier Plex keys.")
    found: dict[str, str] = {}
    for raw_path, raw_key in values.items():
        key = str(raw_key).strip()
        if not key or not key.isascii() or not key.isalnum() or len(key) > 32:
            raise ValueError("A rating key is a short alphanumeric Plex identifier.")
        found[normalize_path(_absolute(str(raw_path)))] = key
    return found


@dataclass(frozen=True, slots=True)
class _Resolved:
    requested: Path
    path: Path | None
    followed: bool
    status: str | None


class PlexCheckOperations:
    """The Plex check, its paced re-sync, the misfile audit and the folder diagnosis."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _va_scope(self) -> dict[str, Any]:
        """0.7.90 (part A): the split-repair scope's arguments of ``read_inventory_index``."""

        settings = self._service._settings()
        return {
            "va_scope": settings.plex_various_artists_split_repair_scope,
            "convention_albums": convention_albums(settings.plex_various_artists_convention_albums),
        }

    # -- resolution ---------------------------------------------------------------------------

    def _resolve(self, paths: Sequence[Path], *, follow: bool) -> list[_Resolved]:
        requested = [_absolute(path) for path in paths]
        keys = [normalize_path(path) for path in requested]
        current: dict[str, tuple[str, str]] = {}
        unique = list(dict.fromkeys(keys))
        with self._service.session_factory() as session:
            for start in range(0, len(unique), _RESOLVE_CHUNK):
                chunk = unique[start : start + _RESOLVE_CHUNK]
                names = ",".join(f":p{index}" for index in range(len(chunk)))
                rows = session.execute(
                    text(
                        "SELECT normalized_path, path, status FROM inventory_records "
                        f"WHERE normalized_path IN ({names})"  # nosec B608 # bound names only
                    ),
                    {f"p{index}": value for index, value in enumerate(chunk)},
                )
                for normalized, path, status in rows:
                    current[str(normalized)] = (str(path), str(status))
            resolved: list[_Resolved] = []
            for path, key in zip(requested, keys, strict=True):
                found = current.get(key)
                if found is not None and found[1] != "unavailable":
                    resolved.append(_Resolved(path, Path(found[0]), False, found[1]))
                    continue
                if follow:
                    history = resolve_inventory_path(session, path)
                    if history is not None and history.status != "unavailable":
                        resolved.append(
                            _Resolved(path, history.path, history.followed, history.status)
                        )
                        continue
                resolved.append(_Resolved(path, None, False, None if found is None else found[1]))
        return resolved

    def _before_key(self, mapper: Any, requested: Path) -> str | None:
        """The rating key the tool's path-identity cache last saw for a (former) path."""

        cache = getattr(self._service, "_plex_path_cache", None)
        lock = getattr(self._service, "_plex_path_cache_lock", None)
        if not isinstance(cache, dict) or lock is None:
            return None
        try:
            key = normalize_plex_path(mapper.to_plex(requested)).casefold()
        except (PlexIntegrationError, ValueError):
            return None
        with lock:
            entry = cache.get(key)
        rating_key = getattr(entry, "rating_key", None)
        return str(rating_key) if rating_key else None

    # -- the check ----------------------------------------------------------------------------

    def check(
        self,
        paths: Sequence[Path],
        *,
        rating_keys: Mapping[str, str] | None = None,
        verify_artwork: bool | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Check written files in Plex (read-only); see the module."""

        if not 1 <= len(paths) <= MAX_CHECK_PATHS:
            raise ValueError(f"A Plex check names 1-{MAX_CHECK_PATHS:,} paths.")
        started = time.monotonic()
        settings = self._service._settings()
        rules = CheckSettings.from_user_settings(settings)
        artwork = rules.artwork if verify_artwork is None else bool(verify_artwork)
        before_keys = _rating_key_map(rating_keys)
        resolved = self._resolve(paths, follow=rules.follow_renames)
        current = list(
            dict.fromkeys(item.path for item in resolved if item.path is not None).keys()
        )
        _plex_settings, client, mapper = self._service._configured_plex(validate_connection=True)
        library_key = str(settings.plex_library_key or "")
        comparison: dict[str, Any] = {"items": [], "lookup_performance": {}}
        if current:
            comparison = self._service.compare_plex(
                current,
                is_cancelled=is_cancelled,
                progress=progress,
                verify_artwork_content=artwork,
            )
            if comparison.get("cancelled") is True:
                return {"cancelled": True, "read_only": True, "items": [], "count": 0}
        compared = {
            normalize_path(Path(str(item.get("source_path")))): item
            for item in cast(list[dict[str, Any]], comparison.get("items", []))
        }
        index = read_inventory_index(
            self._service.session_factory,
            normalized_paths=[normalize_path(path) for path in current],
            va_authority=rules.va_tag_authority,
            **self._va_scope(),
        )
        # 0.7.89: a file without an album-artist tag is a Various Artists album's track when its
        # compilation flag is set; read the flags of those files (bounded).
        flags, flags_unread = (
            compilation_flags(
                [
                    path
                    for path in current
                    if (row := index.get(path)) is not None and not row.album_artist
                ],
                is_cancelled=is_cancelled,
            )
            if rules.va_tag_authority == "enforce"
            else ({}, 0)
        )
        for path in current:
            row = index.get(path)
            if row is not None and normalize_path(path) in flags:
                index.by_path[normalize_path(Path(row.path))] = replace(
                    row, compilation=flags[normalize_path(path)]
                )
        errors: list[str] = []
        # Fresh tracks of every matched item (parts, album, artist) in batched reads.
        keys = sorted(
            {str(item["rating_key"]) for item in compared.values() if item.get("rating_key")}
        )
        tracks: dict[str, PlexTrack] = {}
        if keys and not _cancelled(is_cancelled):
            try:
                tracks = {
                    track.rating_key: track for track in client.list_tracks_by_rating_keys(keys)
                }
            except PlexIntegrationError as exc:
                errors.append(f"track read: {exc}")
        # Files Plex holds as an extra part of another item (compare_plex binds one item to one
        # file, so the second file of a shared item is "not in Plex" there).
        missing = [
            path
            for path in current
            if compared.get(normalize_path(path), {}).get("status") in {None, "not_in_plex"}
        ]
        holders = (
            self._part_holders(client, mapper, library_key, missing, errors)
            if missing and not _cancelled(is_cancelled)
            else {}
        )
        album_keys = sorted(
            {
                key
                for track in (*tracks.values(), *holders.values())
                if (key := track.parent_rating_key) is not None
            }
        )
        albums: dict[str, PlexAlbum] = {}
        if album_keys and not _cancelled(is_cancelled):
            try:
                albums = {album.rating_key: album for album in client.read_albums(album_keys)}
            except PlexIntegrationError as exc:
                errors.append(f"album read: {exc}")
        # One entry per checked current file.
        entries: dict[str, dict[str, Any]] = {}
        split_members: list[SplitMember] = []
        for path in current:
            key = normalize_path(path)
            entry = self._entry(
                path,
                compared.get(key),
                index.get(path),
                tracks,
                holders.get(key),
                albums,
                mapper,
                rules,
            )
            entries[key] = entry
            if entry["_album_rating_key"] is not None:
                split_members.append(
                    SplitMember(
                        path=str(path),
                        folder=str(path.parent),
                        album=entry["tags"]["album"],
                        album_artist=entry["_expected_album_artist"],
                        album_rating_key=entry["_album_rating_key"],
                        plex_album=entry["plex"].get("album"),
                        plex_artist=entry["plex"].get("album_artist"),
                    )
                )
        # 0.7.99: joint credits whose MusicBrainz ids name one member; 0.8.0:
        # credited names of one artist told apart first.
        joint_reads, credit_lookups = (
            self._joint_credit_diagnoses(
                entries, settings, plex_artist_ids=self._plex_credit_ids(client, entries, errors)
            )
            if settings.plex_check_joint_credit_ids != "off" and not _cancelled(is_cancelled)
            else (0, {"online": 0, "skipped": 0, "problems": []})
        )
        sibling_queries = 0
        if rules.album_siblings and split_members and not _cancelled(is_cancelled):
            siblings, sibling_queries = self._sibling_members(
                client, mapper, library_key, split_members, errors
            )
            split_members.extend(siblings)
        splits = album_splits(split_members)
        if splits:
            # 0.7.96 part B: each container's guid, year
            # and artist, the files' original-date frames, and the next step.
            _enrich_splits(splits, albums, client, errors)
        for entry in entries.values():
            unit = album_unit_key(
                str(Path(entry["path"]).parent),
                entry["tags"]["album"],
                entry["_expected_album_artist"],
            )
            entry["album_split"] = None if unit is None else splits.get(unit)
        items: list[dict[str, Any]] = []
        for request in resolved:
            items.append(self._item(request, entries, before_keys, mapper))
        document = self._check_document(
            items,
            comparison=comparison,
            rules=rules,
            artwork=artwork,
            splits=splits,
            errors=errors,
            sibling_queries=sibling_queries,
            started=started,
        )
        document["compilation_flags_read"] = len(flags)
        document["compilation_flags_unread"] = flags_unread
        document["joint_credit_id_reads"] = joint_reads
        document["credit_lookups"] = credit_lookups
        return document

    def _joint_credit_diagnoses(
        self,
        entries: Mapping[str, dict[str, Any]],
        settings: Any,
        *,
        plex_artist_ids: Mapping[str, tuple[str, ...]] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """0.7.99: ``id_diagnosis`` of each entry whose album artist (or its album
        container's) differs from Plex's as a joint credit naming Plex's artist, while its
        MusicBrainz ids name fewer acts; the number of files whose ids were read.

        0.8.0: a stored id a MusicBrainz credit names with the album artist as its
        credited name is ``credited_name`` instead (``plex_check_credited_names``); the second
        value counts the credit lookups.

        0.8.1: the audit's rules (``joint_credit_non_act_tails``,
        ``joint_credit_single_artist_check``). A credit whose other parts are non-act tails
        ("Ricky Lawson & Friends" / Plex "Ricky Lawson") is one act billed by the release, not a
        joint credit: under ``artist_name_release_billing`` = ``release_credit`` the difference
        is the release's billing (``release_billing``, ``reason`` ``non_act_tail``), as "His
        Orchestra" already is. A MusicBrainz artist whose name or alias is the whole credit and
        whose id is the stored one makes the file ``credited_name`` (``source``
        ``musicbrainz_artist_name`` / ``musicbrainz_artist_alias``); another artist's id keeps
        the diagnosis, naming it (``whole_credit_artist``). The searches count among the
        credit lookups (``artist_searches``)."""

        from beatneat.automation.joint_credit_ids import CreditRules, JointCreditIdsOperations
        from beatneat.domain.joint_credit_ids import WholeCreditArtist

        credits = JointCreditIdsOperations(self._service, max_lookups=MAX_CREDIT_LOOKUPS)
        fetch = settings.joint_credit_ids_lookups == "cached_then_lookup"
        accept = settings.plex_check_credited_names == "accept"
        rules = CreditRules.of(settings)
        billing = settings.artist_name_release_billing == "release_credit"
        gateway: Any = None
        asked = False
        reads = 0
        for entry in entries.values():
            differences = cast(dict[str, Any], entry.get("differences") or {})
            album = cast(dict[str, Any], entry.get("album_differences") or {})
            pair = differences.get("album_artist") or album.get("artist")
            if not isinstance(pair, Mapping):
                continue
            file_value = pair.get("file")
            plex_value = pair.get("plex")
            # 0.8.1: the credit's acts split as 0.8.0 did, and as the
            # rules name them (a non-act tail kept with the act before it).
            split = credit_acts(str(file_value or ""), non_act_tails=False)
            acts = joint_acts(str(file_value or ""), non_act_tails=rules.non_act_tails)
            plex_name = str(plex_value or "")
            single = (
                len(split) == 1
                and bool(plex_name)
                and not (is_generic(file_value) or is_generic(plex_value))
            )
            if not single and (
                len(split) < 2 or not any(same_act(act, plex_name) for act in (*split, *acts))
            ):
                continue
            if not single and len(acts) < 2:
                # 0.8.1: one act with a non-act tail, no joint credit.
                if billing and same_act(split[0], plex_name):
                    self._non_act_tail_billing(entry, differences, album, str(file_value))
                continue
            if reads >= MAX_JOINT_CREDIT_READS:
                break
            reads += 1
            identifiers = read_musicbrainz_identifiers(Path(str(entry["path"])))
            if identifiers is None:
                continue
            stored = clean_ids(identifiers.album_artist_ids or identifiers.artist_ids)
            if single:
                if len(stored) != 1:
                    continue
                rating_key = entry.get("plex", {}).get("artist_rating_key")
                matched_ids = (plex_artist_ids or {}).get(rating_key, ())
                same_id = stored[0] in matched_ids
                if matched_ids and not same_id:
                    continue
                if not same_id and not asked:
                    gateway, asked = credits._gateway(), True
                alias = None
                if not same_id and gateway is not None:
                    match, state = credits.whole_credit_artist_of(
                        plex_name, stored, fetch=fetch, gateway=gateway
                    )
                    if match is not None and state == "single_artist":
                        alias = match
                if same_id or alias is not None:
                    source = "shared_musicbrainz_artist_id" if alias is None else alias.reason
                    single_credit = {
                        "code": "credited_name",
                        "album_artist": file_value,
                        "plex_artist": plex_name,
                        "artist_id": stored[0],
                        "source": source,
                        "message": "The file and Plex credit the same MusicBrainz artist.",
                    }
                    self._settle_single_credit(
                        entry, differences, album, single_credit, accept=accept
                    )
                continue
            diagnosis = diagnose_joint_credit(
                str(file_value),
                identifiers.album_artist_ids or identifiers.artist_ids,
                plex_artist=str(plex_value),
                require_plex_member=True,
                non_act_tails=rules.non_act_tails,
            )
            if diagnosis is None:
                continue
            if not asked:
                gateway, asked = credits._gateway(), True
            problems = len(credits.problems)
            credited = (
                None
                if not stored
                else credits.credited_name_of(
                    str(file_value),
                    identifiers,
                    fetch=fetch,
                    plex_artist=str(plex_value),
                    gateway=gateway,
                )
            )
            document: dict[str, Any] | None = None if credited is None else credited.document()
            whole: WholeCreditArtist | None = None
            check = "off"
            if document is None and stored and rules.single_artist_check:
                # 0.8.1: one MusicBrainz artist carrying the whole
                # credit (with or without a release or recording id).
                whole, check = credits.whole_credit_artist_of(
                    str(file_value), stored, fetch=fetch, gateway=gateway
                )
                if whole is not None and check == "single_artist":
                    document = whole.credited_name_document(plex_artist=str(plex_value))
            if document is None:
                # 0.8.0: whether the credit could be read (a lookup that failed
                # leaves the diagnosis as 0.7.99 made it, said so).
                entry["id_diagnosis"] = {
                    **diagnosis.document(),
                    "credit_check": (
                        "unavailable"
                        if gateway is None or len(credits.problems) > problems
                        else "no_credited_name"
                    ),
                    # 0.8.1: what the whole-credit artist search found.
                    "single_artist_check": check,
                    **(
                        {"whole_credit_artist": whole.finding_document()}
                        if whole is not None
                        else {}
                    ),
                }
                continue
            entry["credited_name"] = document
            if not accept:
                entry["id_diagnosis"] = document
                continue
            # Accepted: Plex's artist is the credited artist's own name.
            accepted: list[dict[str, Any]] = entry.setdefault("accepted_differences", [])
            if differences.get("album_artist") is not None:
                accepted.append(
                    {"field": "album_artist", **differences.pop("album_artist"),
                     "reason": "credited_name"}
                )  # fmt: skip
            if album.get("artist") is not None:
                accepted.append(
                    {"field": "album_container_artist", **album.pop("artist"),
                     "reason": "credited_name"}
                )  # fmt: skip
            if not differences and entry.get("comparison_status") == "different":
                entry["comparison_status"] = "synchronized"
        return reads, {
            "online": credits.online_lookups,
            "skipped": credits.lookups_skipped,
            "problems": credits.problems[:5],
            # 0.8.1: the whole-credit artist searches asked online.
            "artist_searches": credits.artist_searches,
        }

    @staticmethod
    def _plex_credit_ids(
        client: Any, entries: Mapping[str, dict[str, Any]], errors: list[str]
    ) -> dict[str, tuple[str, ...]]:
        """Read existing artist IDs from Plex in one bounded batch."""

        read = getattr(client, "read_agent_identities", None)
        if not callable(read):
            return {}
        keys = list(
            dict.fromkeys(
                key
                for entry in entries.values()
                if (
                    entry["differences"].get("album_artist")
                    or entry["album_differences"].get("artist")
                )
                and (key := entry["plex"].get("artist_rating_key"))
            )
        )[:MAX_JOINT_CREDIT_READS]
        if not keys:
            return {}
        try:
            return {item.rating_key: item.musicbrainz_ids for item in read(keys)}
        except (PlexIntegrationError, ValueError) as error:
            errors.append(f"artist match read: {error}")
            return {}

    @staticmethod
    def _settle_single_credit(
        entry: dict[str, Any],
        differences: dict[str, Any],
        album: dict[str, Any],
        document: dict[str, Any],
        *,
        accept: bool,
    ) -> None:
        entry["credited_name"] = document
        if not accept:
            entry["id_diagnosis"] = document
            return
        accepted: list[dict[str, Any]] = entry.setdefault("accepted_differences", [])
        for fields, key, field in (
            (differences, "album_artist", "album_artist"),
            (differences, "artist", "artist"),
            (album, "artist", "album_container_artist"),
        ):
            pair = fields.get(key)
            if (
                isinstance(pair, Mapping)
                and fold_name(pair.get("file")) == fold_name(document["album_artist"])
                and fold_name(pair.get("plex")) == fold_name(document["plex_artist"])
            ):
                accepted.append({"field": field, **fields.pop(key), "reason": "credited_name"})
        if not differences and entry.get("comparison_status") == "different":
            entry["comparison_status"] = "synchronized"
        misfile = entry.get("misfile")
        if misfile and misfile.get("reason") not in {"va_split", "va_needs_research"}:
            entry["misfile"] = {**misfile, "misfiled": False, "reason": "credited_name"}

    @staticmethod
    def _non_act_tail_billing(
        entry: dict[str, Any],
        differences: dict[str, Any],
        album: dict[str, Any],
        album_artist: str,
    ) -> None:
        """0.8.1: the album-artist difference of one act billed with
        non-act tails ("Ricky Lawson & Friends" / Plex "Ricky Lawson") is the release's
        billing (``release_billing``, ``reason`` ``non_act_tail``), as ruling cg keeps "His
        Orchestra"; ``synchronized`` when nothing else differs."""

        from beatneat.domain.joint_credit_ids import non_act_tail_parts

        tails = list(non_act_tail_parts(album_artist))
        billed: list[dict[str, Any]] = entry.setdefault("release_billing", [])
        if differences.get("album_artist") is not None:
            billed.append(
                {"field": "album_artist", **differences.pop("album_artist"),
                 "reason": "non_act_tail", "non_act_tails": tails}
            )  # fmt: skip
        if album.get("artist") is not None:
            billed.append(
                {"field": "album_container_artist", **album.pop("artist"),
                 "reason": "non_act_tail", "non_act_tails": tails}
            )  # fmt: skip
        if not differences and entry.get("comparison_status") == "different":
            entry["comparison_status"] = "synchronized"

    def _entry(
        self,
        path: Path,
        compared: Mapping[str, Any] | None,
        inventory: Any,
        tracks: Mapping[str, PlexTrack],
        holder: PlexTrack | None,
        albums: Mapping[str, PlexAlbum],
        mapper: Any,
        rules: CheckSettings,
    ) -> dict[str, Any]:
        tags = {
            "title": None,
            "artist": getattr(inventory, "artist", None),
            "album_artist": getattr(inventory, "album_artist", None),
            "album": getattr(inventory, "album", None),
            "date": getattr(inventory, "date", None),
        }
        expected = cast(dict[str, Any], (compared or {}).get("expected") or {})
        if expected:
            tags["title"] = expected.get("title")
        various_original = bool(getattr(inventory, "various_original", False))
        compilation = getattr(inventory, "compilation", None)
        tags["compilation"] = compilation
        # 0.7.90 (part A): undecided Various Artists tags (decided_only scope).
        va_decided = bool(getattr(inventory, "va_decided", True))
        expected_artist = expected_album_artist(
            tags["album_artist"],
            tags["artist"],
            various_original=various_original,
            compilation=compilation,
            va_authority=rules.va_tag_authority,
            va_decided=va_decided,
        )
        status = None if compared is None else str(compared.get("status"))
        rating_key = None if compared is None else compared.get("rating_key")
        track = tracks.get(str(rating_key)) if rating_key else None
        strategy = None if compared is None else compared.get("match_strategy")
        differences = {
            field: _pair(value)
            for field, value in cast(
                dict[str, Any], (compared or {}).get("differences") or {}
            ).items()
        }
        if track is None and holder is not None:
            # Held as another part of an item: compare that item with this file's tags.
            track = holder
            rating_key = holder.rating_key
            strategy = "multi_part_holder"
            status = "different"
            differences = self._holder_differences(holder, expected)
            if not differences:
                status = "synchronized"
        release_billing: list[dict[str, Any]] = []
        if rules.release_billing == "release_credit":
            # 0.7.95 (ruling cg): an artist field the file bills by a shorter name of
            # Plex's artist ("Nilsson" / "Harry Nilsson") is the release's own billing, no
            # difference: Plex keeps grouping the track under its artist.
            for field in ("artist", "album_artist"):
                pair = differences.get(field)
                # 0.7.96: any billing form of the act, either direction
                # (a surname, a band billing, an initialism).
                if isinstance(pair, Mapping) and is_act_billing(pair.get("file"), pair.get("plex")):
                    release_billing.append({"field": field, **pair})
                    differences.pop(field)
            if release_billing and not differences and status == "different":
                status = "synchronized"
        plex_path = None
        try:
            plex_path = mapper.to_plex(path)
        except (PlexIntegrationError, ValueError):
            plex_path = None
        parts: PartAnalysis | None = None
        if track is not None and plex_path is not None:
            parts = part_analysis(
                track.file_paths or (track.file_path,),
                plex_path,
                to_local=getattr(mapper, "to_windows", None),
                exists=lambda local: os.path.exists(str(local)),
            )
        plex_values: dict[str, Any] = {}
        if track is not None:
            plex_values = {
                "title": track.title,
                "artist": track.artist,
                "album": track.album,
                "album_artist": track.album_artist,
                "date": track.date,
                "album_rating_key": track.parent_rating_key,
                "artist_rating_key": track.artist_rating_key,
                "poster": track.artwork_path,
            }
        elif compared is not None and compared.get("rating_key"):
            plex_values = {
                field: _plex_side(differences.get(field, {}).get("plex"), expected.get(field))
                if field in differences
                else expected.get(field)
                for field in ("title", "artist", "album", "album_artist", "date")
            }
            plex_values.update(
                album_rating_key=compared.get("artwork_rating_key"),
                artist_rating_key=compared.get("artist_rating_key"),
                poster=compared.get("plex_artwork_path"),
            )
        verdict = None
        if rating_key is not None:
            verdict = misfile_verdict(
                artist=tags["artist"],
                album_artist=tags["album_artist"],
                plex_artist=cast(str | None, plex_values.get("album_artist")),
                various_original=various_original,
                similarity=rules.similarity,
                va_originals_correct=rules.va_originals_correct,
                compilation=compilation,
                va_tag_authority=rules.va_tag_authority,
                release_billing=rules.release_billing == "release_credit",
                va_decided=va_decided,
            )
        album_rating_key = cast(str | None, plex_values.get("album_rating_key"))
        album = albums.get(album_rating_key) if album_rating_key else None
        album_differences: dict[str, Any] = {}
        accepted: list[dict[str, Any]] = []
        if album is not None:
            from beatneat.domain.plex_album_duplicates import agent_album_guid

            article = rules.leading_album_article and agent_album_guid(album.guid) is not None
            if tags["album"] and not album_titles_match(
                tags["album"], album.title, accept_article=article
            ):
                album_differences["title"] = {"file": tags["album"], "plex": album.title}
            pair = differences.get("album")
            if (
                article
                and pair
                and album_titles_match(pair.get("file"), pair.get("plex"), accept_article=True)
            ):
                accepted.append(
                    {"field": "album", **differences.pop("album"), "reason": "leading_article"}
                )
                if not differences and status == "different":
                    status = "synchronized"
            billed = rules.release_billing == "release_credit" and is_act_billing(
                expected_artist, album.artist_title
            )
            if billed:
                release_billing.append(
                    {"field": "album_container_artist", "file": expected_artist,
                     "plex": album.artist_title}
                )  # fmt: skip
            if (
                expected_artist
                and album.artist_title
                and not billed
                and not plex_artist_names_same_identity(expected_artist, album.artist_title)
                # 0.7.89: Plex's Various Artists item in any language is Various Artists.
                and not (
                    is_various_artists_name(expected_artist) and is_generic(album.artist_title)
                )
            ):
                album_differences["artist"] = {
                    "file": expected_artist,
                    "plex": album.artist_title,
                }
            year = str(tags["date"] or "")[:4]
            plex_year = (
                str(album.year)
                if album.year
                else str(album.originally_available_at or "")[:4] or None
            )
            if year.isdigit() and plex_year and year != plex_year:
                album_differences["year"] = {"file": year, "plex": plex_year}
        return {
            "path": str(path),
            "tags": tags,
            "_expected_album_artist": expected_artist,
            "_album_rating_key": album_rating_key if rating_key is not None else None,
            "comparison_status": status,
            "rating_key": None if rating_key is None else str(rating_key),
            "match_strategy": strategy,
            "lookup": None if compared is None else compared.get("lookup"),
            "match_diagnostic": None if compared is None else compared.get("match_diagnostic"),
            "differences": differences,
            "album_differences": album_differences,
            **({"accepted_differences": accepted} if accepted else {}),
            # 0.7.95 (ruling cg): the artist fields kept as the release's billing.
            **({"release_billing": release_billing} if release_billing else {}),
            "artwork_content_status": None
            if compared is None
            else compared.get("artwork_content_status"),
            "plex": plex_values,
            "album": None
            if album is None
            else {
                "rating_key": album.rating_key,
                "title": album.title,
                "artist": album.artist_title,
                "year": album.year,
                "originally_available_at": album.originally_available_at,
                "guid": album.guid,
            },
            "va_original": various_original,
            "misfile": None if verdict is None else verdict.document(),
            "parts": None if parts is None else parts.document(),
        }

    @staticmethod
    def _holder_differences(holder: PlexTrack, expected: Mapping[str, Any]) -> dict[str, Any]:
        found: dict[str, Any] = {}
        values = {
            "title": holder.title,
            "artist": holder.artist,
            "album_artist": holder.album_artist,
            "album": holder.album,
            "date": holder.date,
        }
        for field, plex_value in values.items():
            wanted = expected.get(field)
            if wanted is None:
                continue
            if field in {"artist", "album_artist"}:
                same = plex_artist_names_same_identity(wanted, plex_value)
            elif field == "date":
                same = str(plex_value or "")[: len(str(wanted))] == str(wanted)
            else:
                same = fold_name(wanted) == fold_name(plex_value)
            if not same:
                found[field] = {"file": wanted, "plex": plex_value}
        return found

    def _item(
        self,
        request: _Resolved,
        entries: Mapping[str, dict[str, Any]],
        before_keys: Mapping[str, str],
        mapper: Any,
    ) -> dict[str, Any]:
        requested_key = normalize_path(request.requested)
        before = before_keys.get(requested_key)
        if before is None and request.followed:
            before = self._before_key(mapper, request.requested)
        if request.path is None:
            status = classify(
                in_inventory=False,
                comparison_status=None,
                misfiled=False,
                album_split=False,
                differences={},
                va_split=False,
            )
            return {
                "requested_path": str(request.requested),
                "path": None,
                "followed": False,
                "status": status,
                "status_message": STATUS_MESSAGES[status],
                "inventory_status": request.status,
                "rating_key_before": before,
                "next_step": "Scan the file's folder or resolve the file's path.",
            }
        entry = entries[normalize_path(request.path)]
        misfile = cast(dict[str, Any] | None, entry.get("misfile"))
        split = entry.get("album_split")
        va_split = bool(misfile and misfile.get("reason") == "va_split")
        status = classify(
            in_inventory=True,
            comparison_status=entry["comparison_status"],
            misfiled=bool(misfile and misfile.get("misfiled")) and not va_split,
            album_split=split is not None,
            differences=entry["differences"],
            va_split=va_split,
            # 0.7.90 (part A): undecided Various Artists tags, left where Plex has them.
            va_needs_research=bool(misfile and misfile.get("reason") == "va_needs_research"),
        )
        rating_key = entry["rating_key"]
        parts = cast(dict[str, Any] | None, entry.get("parts"))
        item: dict[str, Any] = {
            "requested_path": str(request.requested),
            "path": entry["path"],
            "followed": request.followed,
            "status": status,
            "status_message": STATUS_MESSAGES[status],
            "rating_key": rating_key,
            "rating_key_before": before,
            "rekeyed": bool(before and rating_key and before != rating_key),
            "match_strategy": entry["match_strategy"],
            "differences": entry["differences"],
            "different_fields": sorted(entry["differences"]),
            "album_differences": entry["album_differences"],
            "artwork_content_status": entry["artwork_content_status"],
            "tags": entry["tags"],
            "plex": entry["plex"],
            "album": entry["album"],
            "va_original": entry["va_original"],
            "misfile": misfile,
            "album_split": split,
        }
        if entry.get("release_billing"):
            # 0.7.95, rule (cg); kept in the item since 0.7.96: the
            # artist fields that are the release's own billing of Plex's artist.
            item["release_billing"] = entry["release_billing"]
        if entry.get("id_diagnosis"):
            # 0.7.99: a joint credit whose MusicBrainz ids name one member.
            item["id_diagnosis"] = entry["id_diagnosis"]
        if entry.get("credited_name"):
            # 0.8.0: one artist credited under the album artist's name.
            item["credited_name"] = entry["credited_name"]
        if entry.get("accepted_differences"):
            item["accepted_differences"] = entry["accepted_differences"]
        if misfile is not None:
            item["misfile"] = {
                **misfile,
                "message": MISFILE_REASONS.get(str(misfile.get("reason")), ""),
            }
        if parts is not None:
            item.update(parts)
            if parts.get("part_problem"):
                item["part_message"] = PART_MESSAGES[str(parts["part_problem"])]
        if entry.get("lookup"):
            item["lookup"] = entry["lookup"]
        if status == "not_in_plex":
            item["match_diagnostic"] = entry.get("match_diagnostic")
        return item

    def _check_document(
        self,
        items: list[dict[str, Any]],
        *,
        comparison: Mapping[str, Any],
        rules: CheckSettings,
        artwork: bool,
        splits: Mapping[str, Any],
        errors: list[str],
        sibling_queries: int,
        started: float,
    ) -> dict[str, Any]:
        counts = {status: sum(item["status"] == status for item in items) for status in STATUSES}
        default_statuses = self.default_resync_statuses()
        # 0.7.99: a joint credit whose ids name one member is not resynced (Plex
        # files it under that member again); its ids are rewritten instead. 0.8.0
        # : nor is one artist's credited name (Plex shows the artist's own name).
        joint = list(
            dict.fromkeys(
                str(item["path"])
                for item in items
                if item.get("path")
                and (item.get("id_diagnosis") or {}).get("code") == "id_names_one_member"
            )
        )
        credited = list(
            dict.fromkeys(
                str(item["path"])
                for item in items
                if item.get("credited_name") and item.get("path")
            )
        )
        resync_paths = list(
            dict.fromkeys(
                str(item["path"])
                for item in items
                if item["status"] in default_statuses
                and item.get("path")
                and left_out_reason(item) is None
            )
        )
        offer = self._service._settings().plex_check_joint_credit_ids == "diagnose_and_offer"
        folders: dict[str, list[str]] = {}
        for item in items:
            if item.get("path"):
                folders.setdefault(str(Path(str(item["path"])).parent), []).append(item["status"])
        missing_folders = sorted(
            folder
            for folder, statuses in folders.items()
            if statuses and all(status == "not_in_plex" for status in statuses)
        )
        return {
            "read_only": True,
            "cancelled": False,
            "items": items,
            "count": len(items),
            "counts": counts,
            "status_messages": dict(STATUS_MESSAGES),
            "resync_statuses": list(default_statuses),
            "resync_paths": resync_paths,
            "resync_count": len(resync_paths),
            "next_step": (
                ("Preview a Plex resync of these files. Confirm the preview with the same files.")
                if resync_paths
                else None
            ),
            "attention_paths": [
                str(item.get("path") or item["requested_path"])
                for item in items
                if item["status"] != "synchronized"
            ],
            "rekeyed_count": sum(bool(item.get("rekeyed")) for item in items),
            "followed_count": sum(bool(item.get("followed")) for item in items),
            "multi_part_count": sum(bool(item.get("multi_part")) for item in items),
            "shared_item_count": sum(item.get("part_problem") == "shared_item" for item in items),
            "stale_part_count": sum(item.get("part_problem") == "stale_parts" for item in items),
            "va_original_count": sum(bool(item.get("va_original")) for item in items),
            # 0.7.89: Various Artists albums' tracks Plex files under another artist.
            "va_split_count": sum(item["status"] == "va_split" for item in items),
            # 0.7.90 (part A): Various Artists-tagged tracks nobody decided (decided_only).
            "va_needs_research_count": sum(item["status"] == "va_needs_research" for item in items),
            "album_difference_count": sum(bool(item.get("album_differences")) for item in items),
            "album_splits": list(splits.values()),
            # 0.7.99: joint credits whose MusicBrainz ids name one member.
            "id_diagnosis_count": len(joint),
            # 0.8.0: one artist credited under the album artist's name.
            "credited_name_count": len(credited),
            "credited_names": (
                {
                    "count": len(credited),
                    "paths": credited[:256],
                    "setting": self._service._settings().plex_check_credited_names,
                    "message": (
                        (
                            "MusicBrainz uses the album artist as a credited name for the "
                            "same artist ID, or credits the whole joint name when the "
                            "joint-credit setting permits it. The IDs agree and Plex shows "
                            "the artist's own name. The difference is "
                        )
                        + (
                            "accepted by the credited-names setting"
                            if self._service._settings().plex_check_credited_names == "accept"
                            else "reported by the credited-names setting"
                        )
                        + " and the files are left out of resync_paths."
                    ),
                }
                if credited
                else None
            ),
            "joint_credit_ids": (
                {
                    "count": len(joint),
                    "paths": joint[:256],
                    "message": (
                        "These files' album artist is a joint credit, but their MusicBrainz ids "
                        "name one member, so Plex files the album under that member after every "
                        "resync: they are left out of resync_paths."
                    ),
                    **(
                        {
                            "next_step": {
                                "operation": "library.joint_credit_ids.preview",
                                "arguments": {"paths": joint[:256]},
                            }
                        }
                        if offer
                        else {}
                    ),
                }
                if joint
                else None
            ),
            # 0.7.96 part B: tracks whose tags Plex did not take (example:
            # "Ice MC"); plex.regroup moves them (plex_regroup_ignored_tags).
            **_ignored_tags_document(items),
            "not_in_plex_folders": missing_folders,
            "folder_diagnosis": (
                {"operation": "plex.check.folder", "arguments": {"folders": missing_folders[:16]}}
                if missing_folders
                else None
            ),
            "artwork_compared": artwork,
            "settings": rules.document(),
            "sibling_folder_queries": sibling_queries,
            "errors": errors,
            "lookup_performance": comparison.get("lookup_performance", {}),
            "artwork_performance": comparison.get("artwork_performance"),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def default_resync_statuses(self) -> tuple[str, ...]:
        settings = self._service._settings()
        statuses = [status for status in DEFAULT_RESYNC_STATUSES if status != "not_in_plex"]
        if settings.plex_check_resync_not_in_plex:
            statuses.append("not_in_plex")
        return tuple(statuses)

    def _folder_tail(self, mapper: Any, folder: Path) -> str | None:
        """The folder's Plex path below the mapping root ("/Artist/Album/"): Plex's ``file=``
        filter is a substring match, so the tail finds both the configured spelling and the
        QNAP volume alias."""

        try:
            plex_folder = PurePosixPath(normalize_plex_path(mapper.to_plex(folder)))
        except (PlexIntegrationError, ValueError):
            return None
        root = PurePosixPath(normalize_plex_path(str(getattr(mapper, "plex_root", "/"))))
        try:
            relative = plex_folder.relative_to(root)
        except ValueError:
            relative = plex_folder.relative_to(plex_folder.anchor)
        if len(relative.parts) >= 1:
            tail = "/" + "/".join(relative.parts)
            if len(PurePosixPath(tail).parts) >= 2:
                return tail
        return str(plex_folder)

    def _folder_tracks(
        self, client: PlexClient, mapper: Any, library_key: str, folder: Path
    ) -> tuple[PlexTrack, ...]:
        tail = self._folder_tail(mapper, folder)
        if tail is None:
            return ()
        return client.list_tracks(library_key, folder=tail, max_pages=1)

    def _part_holders(
        self,
        client: PlexClient,
        mapper: Any,
        library_key: str,
        paths: Sequence[Path],
        errors: list[str],
    ) -> dict[str, PlexTrack]:
        """Plex items holding a file not found by compare_plex as one of their parts."""

        by_folder: dict[str, list[Path]] = {}
        for path in paths:
            by_folder.setdefault(str(path.parent), []).append(path)
        found: dict[str, PlexTrack] = {}
        for folder, members in list(by_folder.items())[:MAX_PART_FOLDER_QUERIES]:
            try:
                tracks = self._folder_tracks(client, mapper, library_key, Path(folder))
            except (PlexIntegrationError, ValueError) as exc:
                errors.append(f"folder query {folder}: {exc}")
                continue
            for path in members:
                try:
                    wanted = mapper.to_plex(path)
                except (PlexIntegrationError, ValueError):
                    continue
                holders = [
                    track
                    for track in tracks
                    if len(track.file_paths) > 1
                    and any(plex_paths_equivalent(wanted, part) for part in track.file_paths)
                ]
                if len(holders) == 1:
                    found[normalize_path(path)] = holders[0]
        return found

    def _sibling_members(
        self,
        client: PlexClient,
        mapper: Any,
        library_key: str,
        members: Sequence[SplitMember],
        errors: list[str],
    ) -> tuple[list[SplitMember], int]:
        """The other Plex tracks of the checked folders (``plex_check_album_siblings``)."""

        checked = {normalize_path(Path(member.path)) for member in members}
        folders = list(dict.fromkeys(member.folder for member in members))[
            :MAX_SIBLING_FOLDER_QUERIES
        ]
        to_local = getattr(mapper, "to_windows", None)
        found: list[tuple[Path, PlexTrack]] = []
        queries = 0
        for folder in folders:
            queries += 1
            try:
                tracks = self._folder_tracks(client, mapper, library_key, Path(folder))
            except (PlexIntegrationError, ValueError) as exc:
                errors.append(f"folder query {folder}: {exc}")
                continue
            for track in tracks:
                local = None if to_local is None else to_local(track.file_path)
                if local is None or str(PurePath(local).parent).casefold() != folder.casefold():
                    continue
                if normalize_path(Path(str(local))) in checked:
                    continue
                found.append((Path(str(local)), track))
        index = read_inventory_index(
            self._service.session_factory,
            normalized_paths=[normalize_path(path) for path, _track in found],
            va_authority=self._service._settings().plex_various_artists_tag_authority,
            **self._va_scope(),
        )
        siblings: list[SplitMember] = []
        for path, track in found:
            row = index.get(path)
            if row is None:
                continue
            siblings.append(
                SplitMember(
                    path=str(path),
                    folder=str(path.parent),
                    album=row.album,
                    album_artist=row.expected_album_artist,
                    album_rating_key=track.parent_rating_key,
                    plex_album=track.album,
                    plex_artist=track.album_artist,
                    checked=False,
                )
            )
        return siblings, queries

    # -- the paced re-sync ----------------------------------------------------------------------

    def _resync_settings(self) -> dict[str, Any]:
        settings = self._service._settings()
        return {
            "plex_check_resync_batch_size": settings.plex_check_resync_batch_size,
            "plex_check_resync_pause_seconds": settings.plex_check_resync_pause_seconds,
            "plex_check_resync_max_paths": settings.plex_check_resync_max_paths,
            "plex_check_resync_verify": settings.plex_check_resync_verify,
            **policy_settings(settings),
        }

    @staticmethod
    def folder_batches(paths: Sequence[str], batch_size: int) -> list[list[str]]:
        """Whole folders per batch (a folder larger than the size is a batch of its own)."""

        items = [
            PlanItem(key=str(path), units=(f"folder:{str(Path(path).parent).casefold()}",))
            for path in dict.fromkeys(str(path) for path in paths)
        ]
        plan = plan_batches(items, max_weight=max(1, batch_size), hard_max_weight=MAX_CHECK_PATHS)
        return [list(batch.items) for batch in plan.batches]

    def _resync_authority(
        self, paths: Sequence[str], fields: Sequence[str] | None
    ) -> dict[str, Any]:
        return {
            "operation": "plex.check.resync",
            "paths": sorted(dict.fromkeys(str(path) for path in paths), key=str.casefold),
            "fields": None if fields is None else sorted(set(fields)),
            "settings": self._resync_settings(),
        }

    def preview_resync(
        self,
        paths: Sequence[Path],
        *,
        statuses: Sequence[str] | None = None,
        fields: Sequence[str] | None = None,
        rating_keys: Mapping[str, str] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Check the files and bind the paced re-sync of the chosen statuses (read-only)."""

        chosen = self._statuses(statuses) or self.default_resync_statuses()
        check = self.check(
            paths, rating_keys=rating_keys, is_cancelled=is_cancelled, progress=progress
        )
        if check.get("cancelled"):
            return {"cancelled": True, "read_only": True}
        settings = self._service._settings()
        items = cast(list[dict[str, Any]], check["items"])
        # 0.8.0: joint credits whose ids name one member and one artist's credited
        # names are left out (0.7.99 left them out of the check's resync_paths only).
        left_out = [
            {"path": str(item["path"]), "reason": reason, "message": LEFT_OUT_MESSAGES[reason]}
            for item in items
            if item["status"] in chosen
            and item.get("path")
            and (reason := left_out_reason(item)) is not None
        ]
        excluded = {entry["path"] for entry in left_out}
        selected = list(
            dict.fromkeys(
                str(item["path"])
                for item in items
                if item["status"] in chosen
                and item.get("path")
                and str(item["path"]) not in excluded
            )
        )
        limit = settings.plex_check_resync_max_paths
        resync = selected[:limit]
        batches, pauses = BatchFailures(settings, len(resync), "resync").plex_steps(
            self.folder_batches(resync, settings.plex_check_resync_batch_size)
        )
        authority = self._resync_authority(resync, fields)
        confirmation = plan_digest(authority) if resync else None
        by_status: dict[str, int] = {}
        for item in items:
            if item.get("path") and str(item["path"]) in set(resync):
                by_status[item["status"]] = by_status.get(item["status"], 0) + 1
        pause = settings.plex_check_resync_pause_seconds
        return {
            "read_only": True,
            "confirmation_id": confirmation,
            "preview_id": confirmation,
            "statuses": list(chosen),
            "fields": None if fields is None else sorted(set(fields)),
            "resync_paths": resync,
            "resync_count": len(resync),
            "resync_by_status": by_status,
            "left_out": left_out[:1_000],
            "left_out_count": len(left_out),
            "truncated": len(selected) > len(resync),
            "not_selected_count": len(selected) - len(resync),
            "batches": [
                {"index": position, "path_count": len(batch), "paths": batch}
                for position, batch in enumerate(batches)
            ],
            "batch_count": len(batches),
            "pause_seconds": pause,
            "estimated_pause_seconds": pause * len(pauses),
            "settings": authority["settings"],
            "check": {key: check[key] for key in ("counts", "rekeyed_count", "album_splits")},
            "items": [item for item in items if item.get("path") in set(resync)][:1_000],
            "note": RESYNC_NOTE,
            "next_step": (
                "Confirm this Plex resync preview with the same files and options."
                if resync
                else None
            ),
        }

    @staticmethod
    def _statuses(statuses: Sequence[str] | None) -> tuple[str, ...]:
        if statuses is None:
            return ()
        chosen = tuple(dict.fromkeys(str(value) for value in statuses))
        unknown = [value for value in chosen if value not in RESYNC_STATUSES]
        if not chosen or unknown:
            raise ValueError(
                "statuses holds values of: " + ", ".join(sorted(RESYNC_STATUSES)) + "."
            )
        return chosen

    def execute_resync(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        fields: Sequence[str] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Re-synchronize the confirmed files through plex.sync in paced batches."""

        names = [str(_absolute(path)) for path in paths]
        if not names:
            raise ValueError("Nothing to re-synchronize; no Plex field changed.")
        authority = self._resync_authority(names, fields)
        if plan_digest(authority) != confirmation_id:
            raise ValueError(
                "The files, the fields or the re-sync settings changed since the preview; "
                "nothing was synchronized. Preview again."
            )
        settings = self._service._settings()
        result = self.resync_paths(
            names,
            fields=fields,
            batch_size=settings.plex_check_resync_batch_size,
            pause_seconds=settings.plex_check_resync_pause_seconds,
            verify=settings.plex_check_resync_verify,
            is_cancelled=is_cancelled,
            progress=progress,
        )
        result["confirmation_id"] = confirmation_id
        if result["status"] == "cancelled" and settings.batch_failure_policy == "pause":
            # The run manager also uses cancellation to pause between songs.
            result.update(
                file_run="resync",
                file_position=len(set(names)) - result["file_counts"]["not_started"],
            )
        return result

    def resync_paths(
        self,
        paths: Sequence[str],
        *,
        fields: Sequence[str] | None,
        batch_size: int,
        pause_seconds: float,
        verify: bool,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        field_scopes: Mapping[str, Sequence[str] | None] | None = None,
        _report: BatchFailures | None = None,
    ) -> dict[str, Any]:
        """The paced re-sync engine: ``plex.sync`` per batch of whole folders (also used by the
        bulk restore). File policies serialize the edits and keep the folder pauses.

        0.7.93 (F5): ``field_scopes`` maps a path to the only fields its re-sync may publish (a
        release-preserved row: title, artist and perhaps the date; a held row's cover-only
        write: the artwork; ``None``: ``fields``); paths are grouped by identical field sets and
        each group is re-synchronized with its own limit."""

        paths = list(dict.fromkeys(paths))
        report = _report or BatchFailures(self._service._settings(), len(paths), "resync")
        if field_scopes:
            return self._resync_scoped(
                paths,
                report=report,
                fields=fields,
                field_scopes=field_scopes,
                batch_size=batch_size,
                pause_seconds=pause_seconds,
                verify=verify,
                is_cancelled=is_cancelled,
                progress=progress,
                sleep=sleep,
            )
        started = time.monotonic()
        batches, pauses = report.plex_steps(self.folder_batches(paths, batch_size))
        allowed = None if fields is None else set(fields)
        first = report.start if _report is None else 0
        done = first
        synced: list[str] = []
        outcomes: list[dict[str, Any]] = []
        if first:
            # A threshold pause runs one song per batch. Keep the original indices and
            # retry list, but never send the already attempted prefix again on Continue.
            previous = report.previous
            if previous.get("confirmation_id") != plan_digest(
                self._resync_authority(paths, fields)
            ):
                from beatneat.ui.messages_write_safety import FILE_AGAIN

                raise ValueError(FILE_AGAIN())
            waiting = {p for group in previous["remaining_batches"] for p in group["paths"]}
            synced = [p for batch in batches[:first] for p in batch if p not in waiting]
            outcomes = previous["batches"][:first]
        stopped: str | None = None
        for position, batch in enumerate(batches[first:], start=first):
            if _cancelled(is_cancelled):
                stopped = "cancelled"
                break
            if position > first and position in pauses and pause_seconds > 0:
                deadline = time.monotonic() + pause_seconds
                while time.monotonic() < deadline:
                    if _cancelled(is_cancelled):
                        break
                    sleep(min(0.5, max(0.0, deadline - time.monotonic())))
                if _cancelled(is_cancelled):
                    stopped = "cancelled"
                    break
            outcome: dict[str, Any] = {"index": position, "path_count": len(batch)}
            batch_paths = [Path(path) for path in batch]
            try:
                preview = self._service.preview_plex_sync(batch_paths, is_cancelled=is_cancelled)
                if preview.get("cancelled") is True:
                    stopped = "cancelled"
                    outcome["status"] = "cancelled"
                    outcomes.append(outcome)
                    break
                executed = self._service.execute_plex_sync(
                    batch_paths,
                    confirmation_id=str(preview["confirmation_id"]),
                    allowed_fields=allowed,
                    is_cancelled=is_cancelled,
                )
            except Exception as exc:  # recorded per batch; the policy decides whether to go on
                outcome.update(status="failed", message=str(exc) or type(exc).__name__)
                outcomes.append(outcome)
                if report.record(exc, count=len(batch), batch=True) == "stop":
                    stopped = report.reason
                    break
                continue
            if executed.get("cancelled") or executed.get("status") == "cancelled":
                stopped = "cancelled"
                outcome["status"] = "cancelled"
                outcomes.append(outcome)
                break
            reply = sync_reply(batch_paths, executed)
            pending = reply.pending
            synced.extend(path for path in batch if Path(path) not in pending)
            failures = reply.failure_count
            if failures:
                report.record(
                    executed.get("failed_items") or executed,
                    count=failures,
                    batch=failures == len(batch),
                )
            report.record(count=len(batch) - failures)
            result_fields: dict[str, Any] = {
                key: executed.get(key)
                for key in (
                    "operation_id",
                    "metadata_update_count",
                    "item_refresh_count",
                    "targeted_scan_count",
                    "library_scan_fallback_count",
                    "artwork_retry_count",
                    "failed_count",
                    "attention_count",
                    "held_split_albums",
                    "elapsed_seconds",
                )
                if key in executed
            }
            outcome.update(status=str(executed.get("status") or "completed"), **result_fields)
            if reply.unconfirmed:
                from beatneat.ui.messages_tools_plex import PLEX_SYNC_UNCONFIRMED

                outcome.update(
                    status="partial",
                    unverified_count=len(reply.unconfirmed),
                    message=PLEX_SYNC_UNCONFIRMED.text,
                )
            if failures == len(batch):
                outcome["status"] = "failed"
            outcomes.append(outcome)
            done += len(batch)
            if report.reason:
                stopped = report.reason
                break
            if progress is not None:
                progress(done, len(paths), f"Plex re-sync batch {position + 1}/{len(batches)}")
        sent = set(synced)
        remaining_batches = [
            {"index": position, "paths": left}
            for position, batch in enumerate(batches)
            if (left := [path for path in batch if path not in sent])
        ]
        verification: dict[str, Any] | None = None
        if verify and synced and not report.reason and not _cancelled(is_cancelled):
            try:
                after = self.check([Path(path) for path in synced], is_cancelled=is_cancelled)
            except Exception as exc:  # the re-sync stands; only its check did not run
                verification = {"error": str(exc) or type(exc).__name__}
            else:
                verification = {
                    "counts": after.get("counts"),
                    "remaining_paths": after.get("attention_paths"),
                    "remaining_count": len(cast(list[str], after.get("attention_paths") or [])),
                    # 0.7.96 part B: the files still not in Plex after the sync's
                    # scans, and the folders to diagnose.
                    "not_in_plex_after_scan": [
                        str(item.get("path"))
                        for item in after.get("items") or ()
                        if item.get("status") == "not_in_plex"
                    ][:500],
                    "not_in_plex_folders": after.get("not_in_plex_folders") or [],
                }
                # 0.7.96 part B: tracks Plex keeps in containers that disagree with
                # their tags are regrouped (plex_regroup_after_write).
                regroup = self._service._plex_regroup().after_resync(
                    [Path(path) for path in synced], origin="plex.check.resync", check=after
                )
                if regroup is not None:
                    verification["regroup"] = regroup
        failed = sum(outcome.get("status") == "failed" for outcome in outcomes)
        if first:
            # Only new failures count towards the next pause, all count in the result.
            report.failed += report.previous["file_counts"]["failed"]
        status = (
            "cancelled"
            if stopped == "cancelled"
            else "failed"
            if failed and not synced
            else "partial"
            if remaining_batches or stopped
            else "completed"
        )
        return {
            **(
                report.document(status, stopped)
                if _report is None
                else {"status": status, "stop_reason": stopped}
            ),
            "batches": outcomes,
            "batch_count": len(batches),
            "batches_run": len(outcomes),
            "batches_failed": failed,
            "synchronized_paths_count": len(synced),
            "remaining_batches": remaining_batches,
            "verification": verification,
            "pause_seconds": pause_seconds,
            "note": RESYNC_NOTE,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def _resync_scoped(
        self,
        paths: Sequence[str],
        *,
        report: BatchFailures,
        fields: Sequence[str] | None,
        field_scopes: Mapping[str, Sequence[str] | None],
        batch_size: int,
        pause_seconds: float,
        verify: bool,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
        sleep: Callable[[float], None],
    ) -> dict[str, Any]:
        """0.7.93 (F5): one re-sync per group of paths with the same allowed fields."""

        started = time.monotonic()
        scopes = {normalize_path(Path(str(path))): scope for path, scope in field_scopes.items()}
        groups: dict[tuple[str, ...] | None, list[str]] = {}
        for path in paths:
            scope = scopes.get(normalize_path(Path(str(path))))
            if scope is None and fields is not None:
                scope = fields
            key = None if scope is None else tuple(sorted(set(scope)))
            groups.setdefault(key, []).append(str(path))
        documents: list[tuple[tuple[str, ...] | None, dict[str, Any]]] = []
        for key, group in groups.items():
            if report.reason or _cancelled(is_cancelled):
                break
            documents.append(
                (
                    key,
                    self.resync_paths(
                        group,
                        _report=report,
                        fields=None if key is None else list(key),
                        batch_size=batch_size,
                        pause_seconds=pause_seconds,
                        verify=verify,
                        is_cancelled=is_cancelled,
                        progress=progress,
                        sleep=sleep,
                    ),
                )
            )
        batches: list[dict[str, Any]] = []
        remaining_batches: list[dict[str, Any]] = []
        remaining: list[str] = []
        counts: dict[str, int] = {}
        errors: list[str] = []
        verified = False
        batch_count = 0
        for key, document in documents:
            for batch in document.get("batches") or []:
                batches.append(
                    {**batch, "index": len(batches), "fields": None if key is None else list(key)}
                )
            remaining_batches.extend(
                {**item, "index": batch_count + item["index"]}
                for item in document["remaining_batches"]
            )
            batch_count += document["batch_count"]
            verification = document.get("verification") or None
            if isinstance(verification, Mapping):
                verified = True
                if verification.get("error"):
                    errors.append(str(verification["error"]))
                remaining.extend(str(path) for path in verification.get("remaining_paths") or [])
                for status, total in (verification.get("counts") or {}).items():
                    counts[str(status)] = counts.get(str(status), 0) + int(total or 0)
        statuses = [str(document.get("status")) for _key, document in documents]
        failed = sum(int(document.get("batches_failed") or 0) for _key, document in documents)
        reasons = [document.get("stop_reason") for _key, document in documents]
        stopped = next((reason for reason in reasons if reason), None)
        if len(documents) < len(groups):
            stopped = stopped or "cancelled"
            for group in list(groups.values())[len(documents) :]:
                for batch in report.plex_steps(self.folder_batches(group, batch_size))[0]:
                    remaining_batches.append({"index": batch_count, "paths": batch})
                    batch_count += 1
        verification_document: dict[str, Any] | None = None
        if verified:
            verification_document = {
                "counts": counts,
                "remaining_paths": remaining,
                "remaining_count": len(remaining),
                **({"error": "; ".join(errors)} if errors else {}),
            }
        status = (
            "cancelled"
            if stopped == "cancelled" and "cancelled" in statuses
            else "failed"
            if statuses and all(status == "failed" for status in statuses)
            else "partial"
            if failed or stopped or any(status != "completed" for status in statuses)
            else "completed"
        )
        return {
            **report.document(status, stopped),
            "batches": batches,
            "batch_count": batch_count,
            "batches_run": sum(int(document.get("batches_run") or 0) for _k, document in documents),
            "batches_failed": failed,
            "synchronized_paths_count": sum(
                int(document.get("synchronized_paths_count") or 0) for _k, document in documents
            ),
            "remaining_batches": remaining_batches,
            "verification": verification_document,
            "field_scopes": [
                {"fields": None if key is None else list(key), "path_count": len(group)}
                for key, group in groups.items()
            ],
            "pause_seconds": pause_seconds,
            "note": RESYNC_NOTE,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    # -- the misfile audit ----------------------------------------------------------------------

    def misfiled_audit(
        self,
        *,
        artists: Sequence[str] | None = None,
        added_since: str | None = None,
        limit: int = 200,
        offset: int = 0,
        report: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int | None, str], None] | None = None,
    ) -> dict[str, Any]:
        """Files Plex lists under an artist their tags do not name (read-only)."""

        if artists is not None and added_since is not None:
            raise ValueError("Name artists or added_since, not both.")
        if artists is not None and not 1 <= len(artists) <= 256:
            raise ValueError("artists names 1-256 Plex artist titles.")
        if isinstance(limit, bool) or not 1 <= int(limit) <= MAX_AUDIT_LIMIT:
            raise ValueError(f"limit is 1-{MAX_AUDIT_LIMIT:,}.")
        if isinstance(offset, bool) or int(offset) < 0:
            raise ValueError("offset is 0 or more.")
        started = time.monotonic()
        settings, client, mapper = self._service._configured_plex(validate_connection=True)
        rules = CheckSettings.from_user_settings(self._service._settings())
        library_key = str(settings.plex_library_key or "")
        scope = "library"
        try:
            if artists is not None:
                scope = "artists"
                catalog = client.list_artists(library_key, is_cancelled=is_cancelled)
                wanted = {fold_name(name) for name in artists}
                chosen = [artist for artist in catalog if fold_name(artist.title) in wanted]
                membership = self._membership(client, chosen, is_cancelled)
                titles = {artist.rating_key: artist for artist in chosen}
            elif added_since is not None:
                scope = "added_since"
                since = _epoch(added_since)
                chosen = list(client.list_artists_added_since(library_key, since_epoch=since))
                membership = self._membership(client, chosen, is_cancelled)
                titles = {artist.rating_key: artist for artist in chosen}
            else:
                catalog = client.list_artists(library_key, is_cancelled=is_cancelled)
                titles = {artist.rating_key: artist for artist in catalog}
                membership = list(
                    client.list_track_membership(
                        library_key, is_cancelled=is_cancelled, progress=progress
                    )
                )
                chosen = list(catalog)
        except PlexIntegrationError as exc:
            raise ValueError(f"Plex did not return the catalog: {exc}") from exc
        if _cancelled(is_cancelled):
            return {"cancelled": True, "read_only": True, "items": [], "count": 0}
        to_local = getattr(mapper, "to_windows", None)
        mapped: list[tuple[PlexTrackMembership, str, Path | None]] = []
        for track in membership:
            for part in track.file_paths:
                local = None if to_local is None else to_local(part)
                mapped.append((track, part, None if local is None else Path(str(local))))
        index = read_inventory_index(
            self._service.session_factory,
            normalized_paths=None
            if scope == "library"
            else [normalize_path(local) for _t, _p, local in mapped if local is not None],
            va_authority=rules.va_tag_authority,
            **self._va_scope(),
        )
        # 0.7.89: compilation flags of the files without an album-artist tag (bounded): under
        # an artist that is not Various Artists the flag makes them va_split; 0.7.90 (part B):
        # under Plex's Various Artists it makes them correctly filed (Various Artists albums'
        # tracks), so those files' flags are read too.
        flags: dict[str, bool] = {}
        flags_unread = 0
        if rules.va_tag_authority == "enforce":
            wanted_flags = []
            for _track, _part, local in mapped:
                if local is None:
                    continue
                row = index.get(local)
                if row is not None and not row.album_artist:
                    wanted_flags.append(local)
            flags, flags_unread = compilation_flags(wanted_flags, is_cancelled=is_cancelled)
        rows: list[dict[str, Any]] = []
        needs_research = 0
        counts = {
            "tracks": len(membership),
            "parts": len(mapped),
            "unmapped": 0,
            "not_in_inventory": 0,
        }
        per_artist: dict[str, dict[str, Any]] = {}
        for track, part, local in mapped:
            artist = titles.get(str(track.artist_rating_key))
            plex_artist = None if artist is None else artist.title
            summary = per_artist.setdefault(
                str(track.artist_rating_key),
                {
                    "rating_key": track.artist_rating_key,
                    "title": plex_artist,
                    "guid": None if artist is None else artist.guid,
                    "agent_matched": False if artist is None else artist.agent_matched,
                    "track_count": 0,
                    "misfiled_count": 0,
                    "tag_names": {},
                },
            )
            summary["track_count"] += 1
            if local is None:
                counts["unmapped"] += 1
                continue
            row = index.get(local)
            if row is None:
                counts["not_in_inventory"] += 1
                continue
            for name in (row.album_artist, row.artist):
                if name:
                    summary["tag_names"][name] = summary["tag_names"].get(name, 0) + 1
            verdict = misfile_verdict(
                artist=row.artist,
                album_artist=row.album_artist,
                plex_artist=plex_artist,
                various_original=row.various_original,
                similarity=rules.similarity,
                va_originals_correct=rules.va_originals_correct,
                compilation=flags.get(normalize_path(local)),
                va_tag_authority=rules.va_tag_authority,
                va_decided=row.va_decided,
                release_billing=rules.release_billing == "release_credit",
            )
            if verdict.reason == "va_needs_research":
                needs_research += 1
            if not verdict.misfiled:
                continue
            summary["misfiled_count"] += 1
            rows.append(
                {
                    "path": str(local),
                    "plex_path": part,
                    "track_rating_key": track.rating_key,
                    "album_rating_key": track.album_rating_key,
                    "artist_rating_key": track.artist_rating_key,
                    "plex_artist": plex_artist,
                    "plex_artist_agent_matched": summary["agent_matched"],
                    "artist": row.artist,
                    "album_artist": row.album_artist,
                    "album": row.album,
                    "va_original": row.various_original,
                    "reason": verdict.reason,
                    "message": MISFILE_REASONS[verdict.reason],
                }
            )
        rows.sort(key=lambda item: (str(item["plex_artist"]).casefold(), item["path"].casefold()))
        artists_document = []
        for summary in per_artist.values():
            names = cast(dict[str, int], summary.pop("tag_names"))
            top = sorted(names.items(), key=lambda pair: (-pair[1], pair[0]))[:5]
            summary["tag_names"] = [name for name, _count in top]
            summary["related"] = (
                any(
                    names_related(summary["title"], name, similarity=rules.similarity)
                    for name in names
                )
                if names
                else None
            )
            if scope != "library" or summary["misfiled_count"]:
                artists_document.append(summary)
        artists_document.sort(key=lambda item: (-int(item["misfiled_count"]), str(item["title"])))
        listed = rows[int(offset) : int(offset) + int(limit)]
        document: dict[str, Any] = {
            "read_only": True,
            "cancelled": False,
            "scope": scope,
            "artists_requested": None if artists is None else list(artists),
            "artists_found": len(chosen) if scope != "library" else None,
            "added_since": added_since,
            "counts": {
                **counts,
                "misfiled": len(rows),
                "va_split": sum(row["reason"] == "va_split" for row in rows),
                # 0.7.90 (part A): undecided Various Artists tags (not misfiled; research them).
                "va_needs_research": needs_research,
                "compilation_flags_read": len(flags),
                "compilation_flags_unread": flags_unread,
            },
            "items": listed,
            "count": len(listed),
            "misfiled_count": len(rows),
            "offset": int(offset),
            "limit": int(limit),
            "truncated": int(offset) + int(limit) < len(rows),
            "paths": [item["path"] for item in listed],
            "artists": artists_document[:500],
            "unrelated_agent_matches": [
                item
                for item in artists_document
                if item.get("agent_matched") and item.get("related") is False
            ][:200],
            "reasons": dict(MISFILE_REASONS),
            "settings": rules.document(),
            "next_step": (
                "Preview and confirm resyncing the misfiled tracks. Check and repair the "
                "artist in Plex when its agent matched an unrelated name."
            ),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        if report:
            document["report"] = self._write_report(rows, document)
        return document

    @staticmethod
    def _membership(
        client: PlexClient,
        artists: Sequence[PlexArtist],
        is_cancelled: Callable[[], bool] | None,
    ) -> list[PlexTrackMembership]:
        found: list[PlexTrackMembership] = []
        for artist in artists:
            if _cancelled(is_cancelled):
                break
            found.extend(client.list_artist_membership(artist.rating_key))
        return found

    def _write_report(
        self, rows: Sequence[Mapping[str, Any]], document: Mapping[str, Any]
    ) -> dict[str, Any]:
        directory = self._service.paths.data_dir / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = directory / f"plex-misfiled-{stamp}-{uuid4().hex[:8]}.jsonl"
        written = 0
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(
                json.dumps(
                    {
                        "kind": "header",
                        "scope": document.get("scope"),
                        "settings": document.get("settings"),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            for start in range(0, len(rows), REPORT_CHUNK):
                for row in rows[start : start + REPORT_CHUNK]:
                    stream.write(json.dumps({"kind": "item", **row}, ensure_ascii=False) + "\n")
                    written += 1
            stream.write(
                json.dumps(
                    {"kind": "summary", "items_written": written, "counts": document.get("counts")},
                    ensure_ascii=False,
                )
                + "\n"
            )
        return {"path": str(path), "format": "jsonl", "items_written": written}

    # -- the folder diagnosis -------------------------------------------------------------------

    def diagnose_folders(
        self,
        folders: Sequence[Path],
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """What the tool sees of folders whose tracks Plex does not list, and what to try."""

        if not 1 <= len(folders) <= MAX_DIAGNOSE_FOLDERS:
            raise ValueError(f"A folder diagnosis names 1-{MAX_DIAGNOSE_FOLDERS} folders.")
        started = time.monotonic()
        settings, client, mapper = self._service._configured_plex(validate_connection=True)
        library_key = str(settings.plex_library_key or "")
        locations: list[str] | None = None
        errors: list[str] = []
        try:
            for library in client.list_music_libraries():
                if library.key == library_key:
                    locations = list(library.locations)
        except PlexIntegrationError as exc:
            errors.append(f"library read: {exc}")
        scanning: bool | None = None
        try:
            scanning = bool(client.library_scan_activities(library_key))
        except (PlexIntegrationError, ValueError):
            scanning = None
        results: list[dict[str, Any]] = []
        for raw in dict.fromkeys(_absolute(folder) for folder in folders):
            if _cancelled(is_cancelled):
                break
            evidence = self._folder_evidence(
                raw, client=client, mapper=mapper, library_key=library_key, locations=locations
            )
            evidence.scan_running = scanning
            suggestions = folder_suggestions(evidence)
            results.append(
                {
                    "folder": str(raw),
                    "plex_folder": evidence.plex_folder,
                    "summary": folder_summary(evidence),
                    "evidence": _evidence_document(evidence),
                    "suggestions": suggestions,
                    "suggestion_codes": [item["code"] for item in suggestions],
                }
            )
        return {
            "read_only": True,
            "folders": results,
            "count": len(results),
            "library_key": library_key,
            "library_locations": locations,
            "scan_running": scanning,
            "errors": errors,
            "name_issue_messages": dict(NAME_ISSUE_MESSAGES),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def _folder_evidence(
        self,
        folder: Path,
        *,
        client: PlexClient,
        mapper: Any,
        library_key: str,
        locations: list[str] | None,
    ) -> FolderEvidence:
        exists = folder.exists()
        is_directory = folder.is_dir()
        plex_folder: str | None
        try:
            plex_folder = normalize_plex_path(mapper.to_plex(folder))
        except (PlexIntegrationError, ValueError):
            plex_folder = None
        evidence = FolderEvidence(
            folder=str(folder),
            plex_folder=plex_folder,
            exists=exists,
            is_directory=is_directory,
            library_key=library_key or None,
        )
        if not exists or not is_directory:
            return evidence
        files: list[Path] = []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.is_file() and is_library_media_path(entry.path):
                        files.append(Path(entry.path))
        except OSError as exc:
            evidence.plex_errors.append(f"folder listing: {exc}")
        files.sort(key=lambda path: path.name.casefold())
        files = files[:MAX_FOLDER_FILES]
        rows = self._inventory_rows(files)
        evidence.inventory_count = len(rows)
        # The folder's names below the mapped root, and the folders from it up to that root.
        relative_parts: tuple[str, ...] = ()
        if plex_folder is not None:
            plex_root = PurePosixPath(normalize_plex_path(str(getattr(mapper, "plex_root", "/"))))
            try:
                relative_parts = PurePosixPath(plex_folder).relative_to(plex_root).parts
            except ValueError:
                relative_parts = PurePosixPath(plex_folder).parts[1:]
        for name in relative_parts:
            issues = name_issues(name)
            if issues:
                evidence.folder_name_issues.append({"name": name, "issues": issues})
        for path in files:
            row = rows.get(normalize_path(path))
            issues = name_issues(path.name)
            if issues:
                evidence.folder_name_issues.append({"name": path.name, "issues": issues})
            if row is not None and row.get("audio_integrity_state") == "fail":
                evidence.damaged_files.append(str(path))
            evidence.audio_files.append(
                {
                    "path": str(path),
                    "name": path.name,
                    "size_bytes": _size(path),
                    "in_library": row is not None,
                    "title": None if row is None else row.get("title"),
                    "artist": None if row is None else row.get("artist"),
                    "album": None if row is None else row.get("album"),
                    "album_artist": None if row is None else row.get("album_artist"),
                    "integrity": None if row is None else row.get("audio_integrity_state"),
                    "duration_seconds": None if row is None else row.get("duration_seconds"),
                    "in_plex": False,
                }
            )
        # .plexignore in the folder or above it, up to the mapped root (or the drive's root
        # when the folder is outside the mapping).
        for ancestor in _mapped_ancestors(folder, mapper):
            candidate = ancestor / ".plexignore"
            if candidate.is_file():
                evidence.plexignore_files.append(str(candidate))
        own = _attributes(folder)
        evidence.reparse_point = "reparse_point" in own
        siblings: list[Path] = []
        try:
            siblings = sorted(
                (child for child in folder.parent.iterdir() if child.is_dir() and child != folder),
                key=lambda path: path.name.casefold(),
            )[:8]
        except OSError:
            siblings = []
        sibling_flags = [_attributes(sibling) for sibling in siblings]
        if sibling_flags:
            common: set[str] = set().union(*sibling_flags)
            extra = sorted(own - common)
            if extra:
                evidence.attribute_differences.append({"name": folder.name, "attributes": extra})
            file_flags: set[str] = set()
            for path in files[:_SAMPLE]:
                file_flags |= _attributes(path)
            sibling_file_flags: set[str] = set()
            for sibling in siblings[:2]:
                try:
                    sample = [child for child in sibling.iterdir() if child.is_file()][:_SAMPLE]
                except OSError:
                    sample = []
                for child in sample:
                    sibling_file_flags |= _attributes(child)
            extra_files = sorted(file_flags - sibling_file_flags)
            if extra_files:
                evidence.attribute_differences.append(
                    {"name": f"{folder.name} (files)", "attributes": extra_files}
                )
        if plex_folder is None:
            return evidence
        if locations is not None:
            folder_key = plex_path_match_key(plex_folder)
            evidence.in_library_locations = any(
                folder_key[: len(location_key)] == location_key
                for location in locations
                if (location_key := plex_path_match_key(location))
            )
        # Plex's items with a part in the folder (one substring query of the folder's tail).
        to_local = getattr(mapper, "to_windows", None)
        try:
            tracks = self._folder_tracks(client, mapper, library_key, folder)
        except (PlexIntegrationError, ValueError) as exc:
            evidence.plex_errors.append(f"folder query: {exc}")
            tracks = ()
        wanted = {
            str(item["path"]): normalize_plex_path(mapper.to_plex(Path(str(item["path"]))))
            for item in evidence.audio_files
        }
        folder_key = plex_path_match_key(plex_folder)
        in_folder = 0
        for track in tracks:
            parts_here = [
                part
                for part in track.file_paths
                if plex_path_match_key(str(PurePosixPath(part).parent)) == folder_key
            ]
            if not parts_here:
                continue
            in_folder += 1
            elsewhere = [part for part in track.file_paths if part not in parts_here]
            for item in evidence.audio_files:
                expected = wanted[str(item["path"])]
                if any(plex_paths_equivalent(expected, part) for part in parts_here):
                    item["in_plex"] = True
                    item["rating_key"] = track.rating_key
                    if elsewhere:
                        evidence.held_as_parts_elsewhere.append(
                            {
                                "path": item["path"],
                                "rating_key": track.rating_key,
                                "title": track.title,
                                "other_parts": [
                                    {
                                        "plex_path": part,
                                        "local_path": None
                                        if to_local is None or to_local(part) is None
                                        else str(to_local(part)),
                                    }
                                    for part in elsewhere
                                ],
                            }
                        )
        evidence.plex_tracks_in_folder = in_folder
        evidence.plex_files_found = sum(bool(item["in_plex"]) for item in evidence.audio_files)
        # The parent folder: do its other subfolders resolve?
        try:
            parent_tracks = self._folder_tracks(client, mapper, library_key, folder.parent)
        except (PlexIntegrationError, ValueError) as exc:
            evidence.plex_errors.append(f"parent query: {exc}")
            parent_tracks = None
        if parent_tracks is not None:
            evidence.parent_plex_tracks = len(parent_tracks)
            sibling_folders: set[tuple[str, ...]] = set()
            for track in parent_tracks:
                parent = plex_path_match_key(str(PurePosixPath(track.file_path).parent))
                if parent != folder_key:
                    sibling_folders.add(parent)
            evidence.sibling_folders_in_plex = len(sibling_folders)
        # Items with the same titles under other paths (the names before a rename).
        for item in evidence.audio_files[:MAX_TITLE_QUERIES]:
            if item["in_plex"]:
                continue
            title = str(item.get("title") or Path(str(item["name"])).stem.split(" - ", 1)[-1])
            title = " ".join(title.split())
            if not title or len(title) > 500:
                continue
            try:
                hits = client.list_tracks(library_key, title=title, max_pages=1)
            except (PlexIntegrationError, ValueError) as exc:
                evidence.plex_errors.append(f"title query {title!r}: {exc}")
                continue
            for track in hits:
                local = None if to_local is None else to_local(track.file_path)
                present = None if local is None else os.path.exists(str(local))
                if present is False:
                    evidence.same_title_elsewhere.append(
                        {
                            "file": item["path"],
                            "rating_key": track.rating_key,
                            "plex_path": track.file_path,
                            "local_path": None if local is None else str(local),
                            "exists": present,
                            "plex_artist": track.album_artist,
                            "plex_album": track.album,
                        }
                    )
        return evidence

    def _inventory_rows(self, files: Sequence[Path]) -> dict[str, dict[str, Any]]:
        keys = [normalize_path(path) for path in files]
        found: dict[str, dict[str, Any]] = {}
        if not keys:
            return found
        with self._service.session_factory() as session:
            for start in range(0, len(keys), _RESOLVE_CHUNK):
                chunk = keys[start : start + _RESOLVE_CHUNK]
                names = ",".join(f":p{index}" for index in range(len(chunk)))
                rows = session.execute(
                    text(
                        "SELECT normalized_path, title, artist, album_artist, album, status, "
                        "audio_integrity_state, duration_seconds, audio_integrity_findings, "
                        "audio_integrity_version, header_duration_seconds, "
                        "fingerprint_duration_seconds, fingerprint_failure_kind "
                        "FROM inventory_records "
                        f"WHERE normalized_path IN ({names})"  # nosec B608 # bound names only
                    ),
                    {f"p{index}": value for index, value in enumerate(chunk)},
                )
                for row in rows:
                    if str(row.status) in {"unavailable", "error"}:
                        continue
                    found[str(row.normalized_path)] = {
                        "title": row.title,
                        "artist": row.artist,
                        "album_artist": row.album_artist,
                        "album": row.album,
                        # 0.8.63: the effective state (outdated when today's audit
                        # does not stand behind the saved verdict; domain/audit_currency).
                        "audio_integrity_state": effective_integrity_state(row._mapping),
                        "duration_seconds": row.duration_seconds,
                    }
        return found


def _mapped_ancestors(folder: Path, mapper: Any) -> list[Path]:
    """The folder and its parents up to the Plex mapping's root (the folders a .plexignore of
    the library can sit in); the folder alone when it is outside the mapping."""

    chain: list[Path] = []
    current = folder
    while True:
        try:
            mapper.to_plex(current)
        except (PlexIntegrationError, ValueError):
            break
        chain.append(current)
        if current.parent == current:
            break
        current = current.parent
    return chain or [folder]


def _size(path: Path) -> int | None:
    try:
        return path.stat().st_size
    except OSError:
        return None


def _epoch(value: str) -> int:
    text_value = str(value).strip()
    if text_value.isdigit():
        return int(text_value)
    try:
        moment = datetime.fromisoformat(text_value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(
            "added_since is an ISO date or time (2026-10-01, 2026-10-01T18:00) or Unix seconds."
        ) from exc
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return int(moment.timestamp())


def _evidence_document(evidence: FolderEvidence) -> dict[str, Any]:
    return {
        "exists": evidence.exists,
        "is_directory": evidence.is_directory,
        "audio_file_count": len(evidence.audio_files),
        "audio_files": evidence.audio_files,
        "inventory_count": evidence.inventory_count,
        "plex_files_found": evidence.plex_files_found,
        "plex_tracks_in_folder": evidence.plex_tracks_in_folder,
        "held_as_parts_elsewhere": evidence.held_as_parts_elsewhere,
        "same_title_elsewhere": evidence.same_title_elsewhere[:50],
        "parent_plex_tracks": evidence.parent_plex_tracks,
        "sibling_folders_in_plex": evidence.sibling_folders_in_plex,
        "in_library_locations": evidence.in_library_locations,
        "plexignore_files": evidence.plexignore_files,
        "name_issues": evidence.folder_name_issues,
        "attribute_differences": evidence.attribute_differences,
        "reparse_point": evidence.reparse_point,
        "damaged_files": evidence.damaged_files,
        "scan_running": evidence.scan_running,
        "errors": evidence.plex_errors,
    }


__all__ = ["MAX_CHECK_PATHS", "PlexCheckOperations"]


# -- 0.7.96 part B: album splits in detail -------------------------------------------

MAX_SPLIT_FRAME_READS = 2_000


def _ignored_tags_document(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The checked tracks whose tags Plex did not take (``plex_regroup_operations.ignored_tags``)
    and the regroup call that moves them."""

    from beatneat.automation.plex_regroup_operations import ignored_tags

    found: list[dict[str, Any]] = []
    for item in items:
        reasons = ignored_tags(item)
        if not reasons:
            continue
        container = item.get("album") or {}
        found.append(
            {
                "path": str(item.get("path") or item.get("requested_path")),
                "rating_key": item.get("rating_key"),
                "reasons": list(reasons),
                "container": {
                    "rating_key": container.get("rating_key"),
                    "title": container.get("title"),
                    "artist": container.get("artist"),
                    "guid": container.get("guid"),
                },
            }
        )
    return {
        "ignored_tags_count": len(found),
        "ignored_tags": found[:500],
        "ignored_tags_next_step": (
            {
                "operation": "plex.regroup.preview",
                "arguments": {"paths": [entry["path"] for entry in found[:1000]]},
                "why": (
                    "Plex did not use these files' tags. The regroup moves each track "
                    "to the album named by its tags."
                ),
            }
            if found
            else None
        ),
    }


def _enrich_splits(
    splits: dict[str, dict[str, Any]],
    albums: Mapping[str, Any],
    client: Any,
    errors: list[str],
) -> None:
    """Add to each split container its guid, year and artist rating key, to each the files'
    original-date frames (``original_date_frames``: path -> TDOR/TORY/originalyear texts; at most
    :data:`MAX_SPLIT_FRAME_READS` files a check), and to each split the next step: a same-folder
    split whose containers share one artist and title goes to
    ``plex.album_duplicates.consolidate.preview`` (its group id); any other to
    ``plex.regroup.preview`` with the split's paths."""

    from beatneat.application.plex_album_duplicates import group_id_for
    from beatneat.audio.album_frames import read_album_frames
    from beatneat.domain.plex_album_duplicates import album_title_identity

    wanted = sorted(
        {
            str(container["album_rating_key"])
            for split in splits.values()
            for container in split["containers"]
            if str(container["album_rating_key"]) not in albums
        }
    )
    known: dict[str, Any] = dict(albums)
    if wanted:
        try:
            known.update({album.rating_key: album for album in client.read_albums(wanted)})
        except PlexIntegrationError as exc:
            errors.append(f"split album read: {exc}")
    reads = 0
    for split in splits.values():
        artists: set[str] = set()
        titles: set[str] = set()
        paths: list[str] = []
        for container in split["containers"]:
            album = known.get(str(container["album_rating_key"]))
            container["guid"] = None if album is None else album.guid
            container["year"] = None if album is None else album.year
            container["artist_rating_key"] = None if album is None else album.artist_rating_key
            if album is not None and album.artist_rating_key:
                artists.add(str(album.artist_rating_key))
            titles.add(album_title_identity(container.get("plex_album")).key)
            frames: dict[str, list[str]] = {}
            for path in container.get("paths") or ():
                paths.append(str(path))
                if reads >= MAX_SPLIT_FRAME_READS:
                    continue
                reads += 1
                found = read_album_frames(Path(path))
                frames[str(path)] = [] if found is None else list(found.get("original_date", []))
            container["original_date_frames"] = frames
        if len(artists) == 1 and len(titles) == 1:
            (artist,) = artists
            (title,) = titles
            split["next_step"] = {
                "operation": "plex.album_duplicates.consolidate.preview",
                # 0.7.97 part B: this folder's containers only.
                "arguments": {"group_ids": [group_id_for(artist, title)], "scope": "same_folder"},
                "why": "one folder's album in containers of one artist and title: a same-folder "
                "split, which is merged by default (the same-folder rule)",
            }
        else:
            split["next_step"] = {
                "operation": "plex.regroup.preview",
                "arguments": {"paths": sorted(paths)[:500]},
                "why": "the containers carry different artists or titles; the regroup merges "
                "them into the album the tags name",
            }
