"""Joint credits whose MusicBrainz ids name one member: audit and id rewrite (0.7.99).

0.7.99. Example: ``Boogie Nights\\Eric Burdon & War - Spill the Wine.m4a`` has the album artist
"Eric Burdon & War" (rule (cj): a joint album's album artist is the joint credit) but "MusicBrainz
Album Artist Id" = "MusicBrainz Artist Id" = War's alone (3e6bbdb8...). Plex matches by that id and
files the album under "War" after every resync, so ``plex.check`` kept offering a resync that cannot
hold (``domain/joint_credit_ids``).

* ``library.joint_credit_ids.audit`` (read-only): the Library files whose album artist joins two
  or more acts (``joint_acts``) with fewer MusicBrainz artist ids than acts, paged (``offset``,
  ``limit``) or for named ``paths``. Each stored id's MusicBrainz name (the cached artist-profile
  lookups) tells an act whose own name joins words ("Simon & Garfunkel": ``single_act``) from a
  member (``id_names_one_member``); without an answer the file is ``unverified``.
* ``library.joint_credit_ids.preview`` (read-only) plans 1-256 files: the full credit's ids, all
  members in the credit's order, from (in order) a reviewer's ``member_ids`` (name -> id), the
  research store's MusicBrainz recording payload of the file's recording, and the release's or
  recording's MusicBrainz artist credit (``MusicBrainzArtistProfileGateway.artist_credit``,
  cached; asked online under ``joint_credit_ids_lookups`` = ``cached_then_lookup``). The stored id
  must be one of them. "MusicBrainz Album Artist Id" becomes the full list; "MusicBrainz Artist
  Id" too when the track artist is the same joint credit. Every other value is the file's own; a
  confirmation id binds every file.
* ``.execute`` re-plans (any change refuses) and writes through the metadata transaction like a
  release-identity repair (``release-ids`` decisions, journal, verified backup, staged copy,
  verification, isolation of a failing file); ``.undo`` restores the files from their verified
  backups (``library.release_ids.repair.undo``'s engine).

``plex_check_joint_credit_ids`` = ``off`` refuses the rewrite; ``plex.check`` diagnoses the
pattern (``id_diagnosis``) and offers this preview instead of the resync under
``diagnose_and_offer`` (default).

0.8.0. On closer reading "Spill the Wine" is no joint credit. MusicBrainz credits the release "Eric
Burdon Declares 'War'" to one artist, War (3e6bbdb8...), under the credited name "Eric Burdon &
War"; the preview refused it rightly (``member_ids_unresolved``). Before a file is diagnosed, the
stored id's credit on the file's release, release group and recording (and the research store's
recording payload) is read (cached; online under ``joint_credit_ids_lookups``): a credit that names
the stored id with the album artist as its credited name is ``credited_name``
(``domain/joint_credit_ids.credited_name``). The audit reports it as its own status and classifies
its findings (``classification``: joint credits vs credited names); the preview skips such a file
(``credited_name``); ``plex.check`` counts the difference as accepted
(``plex_check_credited_names``).

0.8.1. A library-wide audit can report many false ``id_names_one_member`` files
(``domain/joint_credit_ids``). Under
``joint_credit_non_act_tails`` = ``not_acts`` (default) a possessive or generic tail is no act
("Percy Faith and His Orchestra"): such a file is ``single_act`` (``single_act_reason``
``non_act_tail``, ``non_act_tails``) whatever its ids; ``split`` is 0.8.0's split. Under
``joint_credit_single_artist_check`` = ``artist_search`` (default), a file that would otherwise
be ``id_names_one_member``, ``unverified`` or ``other_act`` has its whole credit (its featured
guest left out) searched among MusicBrainz's artists (``MusicBrainzArtistProfileGateway
.search_artists``, cached; online under ``joint_credit_ids_lookups`` and within the per-call
lookup bound): an artist whose name or alias is the whole credit and whose id is the stored one
makes the file ``single_act`` (``single_act_reason`` ``musicbrainz_artist_name`` /
``musicbrainz_artist_alias``, ``single_act_artist``); one whose id is another keeps the finding
and names it (``whole_credit_artist``: likely the right id). No release or recording id is
needed. ``single_artist_check`` says what the search found (``single_artist``,
``other_artist``, ``no_single_artist``, ``not_cached``, ``unavailable``, ``off``). The 0.8.0
single act (the stored id's MusicBrainz name is the whole credit) is ``single_act_reason``
``musicbrainz_artist_name`` too.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from sqlalchemy import select, text

from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.audio.media import inspect_media
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.automation.chunked_runs import chunk_fields, chunked_write, undo_run
from beatneat.automation.isolated_writes import WriteOutcome, stop_document
from beatneat.automation.plex_agent_file_ids import (
    FileIdsPlan,
    PlexAgentFileIdsOperations,
    identifier_write_plan,
)
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import library_sql
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.joint_credit_ids import (
    ARTIST_ALIAS,
    ARTIST_NAME,
    NON_ACT_TAIL,
    CreditedNameDiagnosis,
    CreditName,
    NamedArtist,
    WholeCreditArtist,
    clean_ids,
    credited_name,
    diagnose,
    full_credit_ids,
    joint_acts,
    non_act_tail_parts,
    primary_credit,
    same_act,
    whole_credit_artist,
)
from beatneat.domain.plex_agent_mismatch import musicbrainz_id

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

AUDIT_OPERATION: Final = "library.joint_credit_ids.audit"
PREVIEW_OPERATION: Final = "library.joint_credit_ids.preview"
EXECUTE_OPERATION: Final = "library.joint_credit_ids.execute"
UNDO_OPERATION: Final = "library.joint_credit_ids.undo"
MAX_FILES: Final = 256
MAX_AUDIT_LIMIT: Final = 2_000
MAX_MEMBER_IDS: Final = 32
AUDIT_STATUSES: Final = (
    "id_names_one_member",
    # 0.8.0: one artist credited under the album artist's (joint-looking) name.
    "credited_name",
    "unverified",
    "single_act",
    "other_act",
    "ids_cover_credit",
    "no_ids",
    "unreadable",
)
STATUS_MESSAGES: Final[Mapping[str, str]] = {
    "id_names_one_member": (
        "The album artist joins acts, but the file's MusicBrainz ids name fewer of them (one "
        "member): Plex files the album under that member; rewrite the ids to the full credit."
    ),
    "credited_name": (
        "MusicBrainz credits the file's release (or recording) to the one artist its id names, "
        "under the album artist's name as the credited name (for example War credited as 'Eric "
        "Burdon & War'): the id is right and nothing is rewritten; Plex shows the artist's own "
        "name."
    ),
    "unverified": (
        "The album artist joins acts and the file carries fewer ids than acts, but MusicBrainz "
        "could not say whom the stored id names (an act whose own name joins words, or one member)."
    ),
    "single_act": (
        "One act, not a joint credit: the stored id's MusicBrainz artist carries the whole "
        "credit as its name or an alias (one act whose name joins words), or the credit's other "
        "words name no act ('His Orchestra', 'Friends'); see single_act_reason."
    ),
    "other_act": "A stored id names an act the album artist does not name (another check's).",
    "ids_cover_credit": "The file carries an id for every act of the credit.",
    "no_ids": "The file carries no MusicBrainz artist id.",
    "unreadable": "The file's tags could not be read.",
}
# 0.8.1: why a joint-looking credit is one act.
SINGLE_ACT_REASONS: Final[Mapping[str, str]] = {
    NON_ACT_TAIL: (
        "The credit names one act. Under your joint-credit setting, a tail such as His "
        "Orchestra or The Gang does not name a separate act."
    ),
    ARTIST_NAME: (
        "The stored id's MusicBrainz artist is named the whole credit: one act whose name joins "
        "words."
    ),
    ARTIST_ALIAS: (
        "The stored id's MusicBrainz artist carries the whole credit as an alias: one act, "
        "known by the album artist's name."
    ),
}
# 0.8.1: what the whole-credit artist search found.
SINGLE_ARTIST_CHECKS: Final = (
    "single_artist",
    "other_artist",
    "no_single_artist",
    "not_cached",
    "unavailable",
    "off",
)
UNDO_NOTE: Final = (
    "Undo the joint-credit ID rewrite using its receipt to restore files from verified "
    "backups. With Database history only, those backups were released and the repair "
    "cannot be undone."
)
_UNUSABLE: Final = ("unavailable", "error")
# 0.8.0: the MusicBrainz entities whose artist credit is read, in order (after the
# research store's recording payload).
CREDIT_ENTITIES: Final = ("release", "release-group", "recording")


# Files a preview skips (no joint credit to rewrite), not refusals.
_SKIPPED_REASONS: Final = frozenset({"not_joint_credit", "ids_cover_credit", "credited_name"})


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class CreditRules:
    """0.8.1: ``joint_credit_non_act_tails`` and
    ``joint_credit_single_artist_check``, as the audit, the preview and plex.check apply them."""

    non_act_tails: bool = True
    single_artist_check: bool = True

    @classmethod
    def of(cls, settings: UserSettings) -> CreditRules:
        return cls(
            non_act_tails=settings.joint_credit_non_act_tails == "not_acts",
            single_artist_check=settings.joint_credit_single_artist_check == "artist_search",
        )


def _member_ids(value: Mapping[str, str] | None) -> dict[str, str]:
    """A reviewer's names -> MusicBrainz artist ids (validated)."""

    if not value:
        return {}
    if len(value) > MAX_MEMBER_IDS:
        raise ValueError(f"member_ids names at most {MAX_MEMBER_IDS} acts.")
    found: dict[str, str] = {}
    for name, identifier in value.items():
        clean = musicbrainz_id(str(identifier))
        if not str(name).strip() or clean is None:
            raise ValueError("member_ids maps act names to MusicBrainz artist ids.")
        found[" ".join(str(name).split())] = clean
    return found


class JointCreditIdsOperations:
    """The audit, preview, execute and undo (see the module)."""

    def __init__(self, service: AutomationService, *, max_lookups: int | None = None) -> None:
        self._service = service
        self._names: dict[str, str | None] = {}
        self._problems: list[str] = []
        # 0.8.0: each entity's credit once per call (None: not answered), and at
        # most ``max_lookups`` online lookups (then cached answers only; plex.check's bound).
        self._credit_memo: dict[tuple[str, str], tuple[CreditName, ...] | None] = {}
        self._max_lookups = max_lookups
        self.online_lookups = 0
        self.lookups_skipped = 0
        # 0.8.1: each whole credit's artist search once per call (its
        # candidates, or None with why), counted among the online lookups.
        self._search_memo: dict[str, tuple[tuple[NamedArtist, ...] | None, str]] = {}
        self.artist_searches = 0
        self._whole_notes: dict[str, dict[str, Any]] = {}

    def _settings(self) -> UserSettings:
        return self._service._settings()

    def _gateway(self) -> Any:
        return self._service._musicbrainz_artist_profiles_or_none()

    # -- what MusicBrainz says ------------------------------------------------------------------

    def _id_names(self, gateway: Any, ids: Sequence[str], *, fetch: bool) -> dict[str, str]:
        """MusicBrainz's name of each id it could tell (the cached profile lookups)."""

        found: dict[str, str] = {}
        for identifier in ids:
            if identifier not in self._names:
                name: str | None = None
                if gateway is not None:
                    try:
                        profile = gateway.profile(identifier, fetch=fetch)
                    except TypeError:  # a stand-in without ``fetch``
                        profile = gateway.profile(identifier)
                    except Exception as exc:  # unknown: the file is reported unverified
                        self._problems.append(f"{type(exc).__name__}: {exc}"[:200])
                        profile = None
                    name = None if profile is None else profile.name
                self._names[identifier] = name
            value = self._names[identifier]
            if value:
                found[identifier] = value
        return found

    def _credits(
        self,
        gateway: Any,
        identifiers: Any,
        *,
        fetch: bool,
    ) -> list[tuple[str, list[CreditName]]]:
        """The artist credits that may name every member: the research store's recording
        payload, then the release's and the recording's MusicBrainz credit."""

        from beatneat.application.release_identity import recording_payload

        sources: list[tuple[str, list[CreditName]]] = []
        recording = next(iter(clean_ids(identifiers.recording_id)), None)
        release = next(iter(clean_ids(identifiers.album_id)), None)
        # 0.8.0: the release group's credit too (a file may carry only its id).
        group = next(iter(clean_ids(identifiers.release_group_id)), None)
        if recording is not None:
            with self._service.session_factory() as session:
                payload = recording_payload(session, run_id=None, recording_id=recording)
            names = [
                CreditName(
                    name=str(entry.get("credited_name") or entry.get("canonical_name") or ""),
                    artist_id=str(entry.get("artist_id") or ""),
                    artist_name=entry.get("canonical_name"),
                )
                for entry in (payload or {}).get("artist_identities") or ()
                if isinstance(entry, Mapping)
            ]
            if names:
                sources.append(("research_store", names))
        for entity, identifier in zip(CREDIT_ENTITIES, (release, group, recording), strict=True):
            if identifier is None:
                continue
            credit = self._credit(gateway, entity, identifier, fetch=fetch)
            if credit:
                sources.append((f"musicbrainz_{entity}_credit", list(credit)))
        return sources

    def _credit(
        self, gateway: Any, entity: str, identifier: str, *, fetch: bool
    ) -> tuple[CreditName, ...] | None:
        """One entity's MusicBrainz artist credit (cached by the gateway, kept per call)."""

        key = (entity, identifier)
        if key in self._credit_memo:
            return self._credit_memo[key]
        lookup = getattr(gateway, "artist_credit", None)
        if not callable(lookup):
            return None
        online = fetch
        if online and self._max_lookups is not None and self.online_lookups >= self._max_lookups:
            online = False
            self.lookups_skipped += 1
        try:
            credit = lookup(entity, identifier, fetch=online)
        except ValueError:  # an entity this gateway (or a stand-in) does not know
            credit = None
        except Exception as exc:  # another source may still name every member
            self._problems.append(f"{type(exc).__name__}: {exc}"[:200])
            return None
        if online:
            self.online_lookups += 1
        found = (
            None
            if not credit
            else tuple(
                CreditName(
                    name=entry.name, artist_id=entry.artist_id, artist_name=entry.artist_name
                )
                for entry in credit
            )
        )
        self._credit_memo[key] = found
        return found

    def credited_name_of(
        self,
        album_artist: str,
        identifiers: Any,
        *,
        fetch: bool,
        plex_artist: str | None = None,
        gateway: Any = None,
    ) -> CreditedNameDiagnosis | None:
        """0.8.0: ``credited_name`` when a credit of the file's release, release
        group or recording names a stored id with the album artist as its credited name."""

        stored = clean_ids(identifiers.album_artist_ids or identifiers.artist_ids)
        if not stored:
            return None
        found = gateway if gateway is not None else self._gateway()
        return credited_name(
            album_artist,
            stored,
            self._credits(found, identifiers, fetch=fetch),
            plex_artist=plex_artist,
        )

    def _search(
        self, gateway: Any, name: str, *, fetch: bool
    ) -> tuple[tuple[NamedArtist, ...] | None, str]:
        """0.8.1: the MusicBrainz artists a search for ``name`` finds
        (cached by the gateway, kept per call; within the online-lookup bound), or None with
        ``not_cached`` / ``unavailable``."""

        key = " ".join(name.split()).casefold()
        if key in self._search_memo:
            return self._search_memo[key]
        search = getattr(gateway, "search_artists", None)
        if gateway is None or not callable(search):
            return None, "unavailable"
        online = fetch
        if online and self._max_lookups is not None and self.online_lookups >= self._max_lookups:
            online = False
            self.lookups_skipped += 1
        outcome: tuple[tuple[NamedArtist, ...] | None, str]
        try:
            found = search(name, fetch=online)
        except Exception as exc:  # the credit stays as the other checks left it, said so
            self._problems.append(f"{type(exc).__name__}: {exc}"[:200])
            outcome = (None, "unavailable")
        else:
            if online:
                self.online_lookups += 1
                self.artist_searches += 1
            outcome = (
                (None, "not_cached")
                if found is None
                else (
                    tuple(
                        NamedArtist(
                            artist_id=str(getattr(entry, "artist_id", "") or ""),
                            name=getattr(entry, "name", None),
                            aliases=tuple(str(alias) for alias in getattr(entry, "aliases", ())),
                            score=getattr(entry, "score", None),
                            disambiguation=getattr(entry, "disambiguation", None),
                        )
                        for entry in found
                    ),
                    "searched",
                )
            )
        self._search_memo[key] = outcome
        return outcome

    def whole_credit_artist_of(
        self,
        album_artist: str,
        stored_ids: Sequence[str],
        *,
        fetch: bool,
        gateway: Any = None,
    ) -> tuple[WholeCreditArtist | None, str]:
        """0.8.1: the MusicBrainz artist whose name or alias is the
        whole credit (its featured guest left out), and what the search found
        (``SINGLE_ARTIST_CHECKS`` but ``off``): ``single_artist`` when it is a stored id's,
        ``other_artist`` when another's. Needs no release or recording id."""

        primary = primary_credit(album_artist)
        if not primary:
            return None, "no_single_artist"
        found = gateway if gateway is not None else self._gateway()
        candidates, state = self._search(found, primary, fetch=fetch)
        if candidates is None:
            return None, state
        match = whole_credit_artist(album_artist, candidates, stored_ids=stored_ids)
        if match is None:
            return None, "no_single_artist"
        return match, "single_artist" if match.names_stored(stored_ids) else "other_artist"

    @property
    def problems(self) -> list[str]:
        return list(self._problems)

    # -- the audit ------------------------------------------------------------------------------

    def _candidates(self, paths: Sequence[Path] | None) -> list[tuple[int, str, str]]:
        """Inventory files whose album artist joins two or more acts (id, path, album artist)."""

        wanted = None if paths is None else {normalize_path(Path(path)) for path in paths}
        rows: list[tuple[int, str, str]] = []
        statement = (
            "SELECT id, path, normalized_path, album_artist, status FROM inventory_records "
            "WHERE album_artist IS NOT NULL AND album_artist != ''"
        )
        with self._service.session_factory() as session:
            values: dict[str, Any] = {}
            if wanted is None:
                library, values = library_sql(session)
                statement += f" AND {library}"
            for record_id, path, normalized, album_artist, status in session.execute(
                text(statement), values
            ):
                if str(status) in _UNUSABLE:
                    continue
                if wanted is not None and str(normalized) not in wanted:
                    continue
                # 0.8.1: every joint-looking credit (its non-act
                # tails split, as 0.8.0 did), so a file the rules call one act says why.
                if len(joint_acts(str(album_artist), non_act_tails=False)) >= 2:
                    rows.append((int(record_id), str(path), str(album_artist)))
        rows.sort(key=lambda row: (row[1].casefold(), row[0]))
        return rows

    def audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        statuses: Sequence[str] | None = None,
        offset: int = 0,
        limit: int = 200,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """``library.joint_credit_ids.audit`` (read-only; see the module)."""

        if not 1 <= int(limit) <= MAX_AUDIT_LIMIT:
            raise ValueError(f"limit is 1-{MAX_AUDIT_LIMIT:,}.")
        if int(offset) < 0:
            raise ValueError("offset is 0 or more.")
        if statuses is not None and not set(statuses) <= set(AUDIT_STATUSES):
            raise ValueError(f"statuses holds values of: {', '.join(AUDIT_STATUSES)}.")
        settings = self._settings()
        fetch = settings.joint_credit_ids_lookups == "cached_then_lookup"
        rules = CreditRules.of(settings)
        gateway = self._gateway()
        candidates = self._candidates(paths)
        page = candidates[int(offset) : int(offset) + int(limit)]
        items: list[dict[str, Any]] = []
        for record_id, path, album_artist in page:
            if is_cancelled is not None and is_cancelled():
                break
            items.append(
                self._audit_item(record_id, path, album_artist, gateway, fetch=fetch, rules=rules)
            )
        counts = {
            status: sum(item["status"] == status for item in items) for status in AUDIT_STATUSES
        }
        # 0.8.1: why the single acts are one act, and the findings
        # whose whole credit one MusicBrainz artist carries (another than the stored id's).
        reasons = {
            reason: sum(item.get("single_act_reason") == reason for item in items)
            for reason in SINGLE_ACT_REASONS
        }
        whole = sum(
            bool(item.get("whole_credit_artist"))
            for item in items
            if item["status"] == "id_names_one_member"
        )
        listed = [item for item in items if statuses is None or item["status"] in statuses]
        rewritable = [item["path"] for item in listed if item["status"] == "id_names_one_member"]
        return {
            "read_only": True,
            "items": listed,
            "count": len(listed),
            "counts": counts,
            # 0.8.0: the findings 0.7.99 called id_names_one_member, classified.
            "classification": classification(counts, whole_credit_artist=whole),
            "single_act_reasons": reasons,
            "whole_credit_artist_count": sum(
                bool(item.get("whole_credit_artist")) for item in items
            ),
            "artist_searches": self.artist_searches,
            "joint_credit_files": len(candidates),
            "files_checked": len(items),
            "offset": int(offset),
            "limit": int(limit),
            "next_offset": (
                int(offset) + int(limit) if int(offset) + int(limit) < len(candidates) else None
            ),
            "status_messages": dict(STATUS_MESSAGES),
            "single_act_reason_messages": dict(SINGLE_ACT_REASONS),
            "musicbrainz_lookup_problems": self._problems[:5],
            "identity_check": "unavailable" if gateway is None or self._problems else "weighed",
            "settings": self.settings_document(settings),
            "next_step": (
                {"operation": PREVIEW_OPERATION, "arguments": {"paths": rewritable[:MAX_FILES]}}
                if rewritable and settings.plex_check_joint_credit_ids != "off"
                else None
            ),
            "media_changed": False,
        }

    def _audit_item(
        self,
        record_id: int,
        path: str,
        album_artist: str,
        gateway: Any,
        *,
        fetch: bool,
        rules: CreditRules | None = None,
    ) -> dict[str, Any]:
        rules = CreditRules() if rules is None else rules
        acts = joint_acts(album_artist, non_act_tails=rules.non_act_tails)
        tails = non_act_tail_parts(album_artist) if rules.non_act_tails else ()
        item: dict[str, Any] = {
            "path": path,
            "record_id": record_id,
            "album_artist": album_artist,
            # 0.8.1: one act when every other part is a non-act tail.
            "acts": list(acts) if acts else [primary_credit(album_artist)],
        }
        if tails:
            item["non_act_tails"] = list(tails)
        identifiers = read_musicbrainz_identifiers(Path(path))
        if identifiers is None:
            return {**item, "status": "unreadable", "message": STATUS_MESSAGES["unreadable"]}
        stored = clean_ids(identifiers.album_artist_ids or identifiers.artist_ids)
        item["stored_ids"] = list(stored)
        if len(acts) < 2:
            # 0.8.1: "Percy Faith and His Orchestra" is one act,
            # whatever its ids (the candidates are joint-looking credits, split as 0.8.0 did).
            return self._single_act(item, NON_ACT_TAIL)
        if not stored:
            status = "no_ids"
        elif len(stored) >= len(acts):
            status = "ids_cover_credit"
        else:
            names = self._id_names(gateway, stored, fetch=fetch)
            item["stored_id_names"] = names
            diagnosis = diagnose(
                album_artist, stored, id_names=names, non_act_tails=rules.non_act_tails
            )
            single = next(
                (
                    (identifier, name)
                    for identifier, name in names.items()
                    if same_act(name, album_artist)
                ),
                None,
            )
            if single is not None:
                item["single_act_artist"] = {
                    "artist_id": single[0],
                    "artist_name": single[1],
                    "matched_by": "name",
                    "matched_name": single[1],
                    "reason": ARTIST_NAME,
                    "source": "musicbrainz_artist_profile",
                }
                return self._single_act(item, ARTIST_NAME)
            credited = (
                None
                if diagnosis is None
                else self.credited_name_of(album_artist, identifiers, fetch=fetch, gateway=gateway)
            )
            if credited is not None:
                # 0.8.0: one artist credited under the album artist's name.
                status = "credited_name"
                item["credited_name"] = credited.document()
            else:
                # 0.8.1: one MusicBrainz artist carrying the whole
                # credit as its name or an alias (with or without a release or recording id).
                whole, check = (
                    self.whole_credit_artist_of(album_artist, stored, fetch=fetch, gateway=gateway)
                    if rules.single_artist_check
                    else (None, "off")
                )
                item["single_artist_check"] = check
                if whole is not None and check == "single_artist":
                    item["single_act_artist"] = whole.single_act_document()
                    return self._single_act(item, whole.reason)
                if whole is not None:
                    item["whole_credit_artist"] = whole.finding_document()
                if diagnosis is None:
                    status = "other_act"
                elif len(names) < len(stored):
                    status = "unverified"
                else:
                    status = "id_names_one_member"
                    item["missing_acts"] = list(diagnosis.missing_acts)
        return {**item, "status": status, "message": STATUS_MESSAGES[status]}

    @staticmethod
    def _single_act(item: dict[str, Any], reason: str) -> dict[str, Any]:
        """0.8.1: a ``single_act`` item with why it is one act."""

        return {
            **item,
            "status": "single_act",
            "single_act_reason": reason,
            "message": SINGLE_ACT_REASONS[reason],
        }

    @staticmethod
    def settings_document(settings: UserSettings) -> dict[str, Any]:
        return {
            "plex_check_joint_credit_ids": settings.plex_check_joint_credit_ids,
            "joint_credit_ids_lookups": settings.joint_credit_ids_lookups,
            "plex_check_credited_names": settings.plex_check_credited_names,
            # 0.8.1.
            "joint_credit_non_act_tails": settings.joint_credit_non_act_tails,
            "joint_credit_single_artist_check": settings.joint_credit_single_artist_check,
        }

    # -- the rewrite ----------------------------------------------------------------------------

    def _plan(self, paths: Sequence[Path], member_ids: Mapping[str, str] | None) -> dict[str, Any]:
        settings = self._settings()
        if settings.plex_check_joint_credit_ids == "off":
            raise ValueError(
                "The Plex check for joint-credit IDs is off. Joint credits' MusicBrainz "
                "IDs are kept as they are."
            )
        if not 1 <= len(paths) <= MAX_FILES:
            raise ValueError(f"A joint-credit id rewrite names 1-{MAX_FILES} files.")
        if not settings.backup_directory:
            raise ValueError("Choose a backup directory in Safety settings first.")
        reviewer = _member_ids(member_ids)
        backup_root = Path(settings.backup_directory).expanduser().resolve(strict=False)
        fetch = settings.joint_credit_ids_lookups == "cached_then_lookup"
        rules = CreditRules.of(settings)
        gateway = self._gateway()
        requested = {
            normalize_path(Path(path).expanduser().absolute()): Path(path) for path in paths
        }
        with self._service.session_factory() as session:
            roots = RootRepository(session).list_roots()
            rows = {
                str(row.normalized_path): row
                for row in session.execute(
                    select(
                        InventoryRecordModel.id,
                        InventoryRecordModel.path,
                        InventoryRecordModel.normalized_path,
                        InventoryRecordModel.status,
                        InventoryRecordModel.audio_integrity_state,
                        InventoryRecordModel.audio_integrity_findings,
                    ).where(InventoryRecordModel.normalized_path.in_(list(requested)))
                )
            }
        # 0.8.63: each file's verdict as the damaged-source rule reads it (an outdated one is
        # judged again in memory, bounded; write_readiness.stored_integrity).
        from beatneat.application.write_readiness import stored_integrity

        integrity = stored_integrity(
            self._service.session_factory, (int(row.id) for row in rows.values())
        )
        plans: list[FileIdsPlan] = []
        refused: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        sources: dict[str, str] = {}
        # 0.8.1: a planned file's whole-credit artist (informational).
        self._whole_notes = {}
        for key, given in requested.items():
            row = rows.get(key)
            if row is None or str(row.status) in _UNUSABLE:
                refused.append(
                    {
                        "path": str(given),
                        "reason": "not_current_inventory",
                        "message": "The file is not a current Library file; scan its folder.",
                    }
                )
                continue
            # The inventory's spelling of the file (never a request's or a journal's).
            outcome, source = self._plan_file(
                Path(str(row.path)),
                int(row.id),
                integrity.get(int(row.id), (None, None)),
                reviewer=reviewer,
                gateway=gateway,
                fetch=fetch,
                roots=roots,
                settings=settings,
                rules=rules,
            )
            if isinstance(outcome, FileIdsPlan):
                plans.append(outcome)
                if source:
                    sources[str(outcome.path)] = source
            elif outcome.get("reason") in _SKIPPED_REASONS:
                skipped.append(outcome)
            else:
                refused.append(outcome)
        authority = {
            "operation": "library.joint_credit_ids",
            "backup_root": str(backup_root),
            "member_ids": dict(sorted(reviewer.items())),
            "files": [plan.authority() for plan in plans],
        }
        return {
            "files": plans,
            "confirmation_id": _digest(authority) if plans else None,
            "refused": refused,
            "skipped": skipped,
            "sources": sources,
            "backup_root": backup_root,
            "settings": settings,
        }

    def _plan_file(
        self,
        path: Path,
        record_id: int,
        integrity: tuple[str | None, str | None],
        *,
        reviewer: Mapping[str, str],
        gateway: Any,
        fetch: bool,
        roots: Sequence[Any],
        settings: UserSettings,
        rules: CreditRules | None = None,
    ) -> tuple[FileIdsPlan | dict[str, Any], str | None]:
        def refuse(reason: str, message: str, **extra: Any) -> dict[str, Any]:
            return {"path": str(path), "reason": reason, "message": message, **extra}

        rules = CreditRules() if rules is None else rules
        try:
            stat = path.stat()
        except OSError:
            return refuse("unavailable", "The file is not available."), None
        identifiers = read_musicbrainz_identifiers(path)
        inspection = inspect_media(path)
        if identifiers is None or inspection.status == "error":
            return refuse("unreadable", "The file's tags could not be read."), None
        album_artist = inspection.metadata.album_artist
        acts = joint_acts(album_artist, non_act_tails=rules.non_act_tails)
        stored = clean_ids(identifiers.album_artist_ids or identifiers.artist_ids)
        if len(acts) < 2:
            tails = non_act_tail_parts(album_artist) if rules.non_act_tails else ()
            # 0.8.1: one act billed with a non-act tail, said so.
            extra: dict[str, Any] = (
                {"single_act_reason": NON_ACT_TAIL, "non_act_tails": list(tails)} if tails else {}
            )
            return refuse("not_joint_credit", "The album artist names one act.", **extra), None
        if len(stored) >= len(acts):
            return refuse("ids_cover_credit", STATUS_MESSAGES["ids_cover_credit"]), None
        if not stored:
            return refuse("no_ids", STATUS_MESSAGES["no_ids"]), None
        names = self._id_names(gateway, stored, fetch=fetch)
        if any(same_act(name, album_artist) for name in names.values()):
            return (
                refuse(
                    "single_act", SINGLE_ACT_REASONS[ARTIST_NAME], single_act_reason=ARTIST_NAME
                ),
                None,
            )
        diagnosis = diagnose(
            album_artist, stored, id_names=names, non_act_tails=rules.non_act_tails
        )
        # 0.8.0: one artist credited under the album artist's name is no joint
        # credit; its id is right (skipped, never rewritten).
        credited = (
            None
            if diagnosis is None
            else self.credited_name_of(str(album_artist), identifiers, fetch=fetch, gateway=gateway)
        )
        if credited is not None:
            return (
                refuse(
                    "credited_name",
                    STATUS_MESSAGES["credited_name"],
                    credited_name=credited.document(),
                ),
                None,
            )
        # 0.8.1: one MusicBrainz artist carrying the whole credit.
        whole, _check = (
            self.whole_credit_artist_of(str(album_artist), stored, fetch=fetch, gateway=gateway)
            if rules.single_artist_check
            else (None, "off")
        )
        if whole is not None and whole.names_stored(stored):
            return (
                refuse(
                    "single_act",
                    SINGLE_ACT_REASONS[whole.reason],
                    single_act_reason=whole.reason,
                    single_act_artist=whole.single_act_document(),
                ),
                None,
            )
        noted: dict[str, Any] = (
            {} if whole is None else {"whole_credit_artist": whole.finding_document()}
        )
        if diagnosis is None:
            return refuse("other_act", STATUS_MESSAGES["other_act"], **noted), None
        if whole is not None:
            self._whole_notes[str(path)] = whole.finding_document()
        candidates: list[tuple[str, list[CreditName]]] = []
        if reviewer:
            candidates.append(
                (
                    "member_ids",
                    [CreditName(name=name, artist_id=value) for name, value in reviewer.items()],
                )
            )
        candidates.extend(self._credits(gateway, identifiers, fetch=fetch))
        resolved: tuple[str, ...] | None = None
        source: str | None = None
        unresolved: tuple[str, ...] = acts
        # The stored ids name their members by MusicBrainz's own names (War for 3e6bbdb8...).
        known = [CreditName(name=name, artist_id=value) for value, name in names.items()]
        unresolved = full_credit_ids(acts, stored, known)[1] or acts
        for name, credit in candidates:
            ids, missing = full_credit_ids(acts, stored, [*credit, *known])
            if ids is not None:
                resolved, source = ids, name
                break
            if missing and len(missing) < len(unresolved):
                unresolved = missing
        if resolved is None:
            return (
                refuse(
                    "member_ids_unresolved",
                    "No cached MusicBrainz credit names every member of the credit with the "
                    "stored id among them; name the missing members' MusicBrainz artist ids in "
                    "member_ids.",
                    acts=list(acts),
                    unresolved_acts=list(unresolved),
                    sources_tried=[name for name, _credit in candidates],
                    **noted,
                ),
                None,
            )
        replaced: dict[str, tuple[str, ...]] = {"album_artist_ids": resolved}
        artist = "; ".join(inspection.metadata.artists) or None
        artist_ids = clean_ids(identifiers.artist_ids)
        if (
            artist_ids
            and same_act(artist, album_artist)
            and set(artist_ids) <= set(resolved)
            and artist_ids != resolved
        ):
            replaced["artist_ids"] = resolved
        return (
            identifier_write_plan(
                path,
                record_id,
                integrity,
                stat=stat,
                identifiers=identifiers,
                replaced=replaced,
                roots=roots,
                settings=settings,
                session_factory=self._service.session_factory,
            ),
            source,
        )

    def preview(
        self, *, paths: Sequence[Path], member_ids: Mapping[str, str] | None = None
    ) -> dict[str, Any]:
        """``library.joint_credit_ids.preview`` (read-only)."""

        planned = self._plan(paths, member_ids)
        files = cast(list[FileIdsPlan], planned["files"])
        capacity = self._service._recovery_capacity(
            cast(Path, planned["backup_root"]),
            planned_file_count=len(files),
            planned_bytes=sum(plan.size_bytes for plan in files),
            reserve=False,
        )
        from beatneat.automation.serialization import jsonable

        return {
            "confirmation_id": planned["confirmation_id"],
            "preview_id": planned["confirmation_id"],
            "files": [
                {
                    **plan.document(),
                    "credit_source": planned["sources"].get(str(plan.path)),
                    # 0.8.1: one MusicBrainz artist carrying the
                    # whole credit, when the search found one (another than the stored id's).
                    **(
                        {"whole_credit_artist": self._whole_notes[str(plan.path)]}
                        if str(plan.path) in self._whole_notes
                        else {}
                    ),
                }
                for plan in files
            ],
            "file_count": len(files),
            "refused": planned["refused"],
            "refused_count": len(planned["refused"]),
            "skipped": planned["skipped"],
            "skipped_count": len(planned["skipped"]),
            "musicbrainz_lookup_problems": self._problems[:5],
            "fields_written": ["musicbrainz"],
            "path_changes": [],
            "recovery_capacity": jsonable(capacity),
            "settings": self.settings_document(cast(UserSettings, planned["settings"])),
            "undo": {"available": True, "note": UNDO_NOTE},
            "media_changed": False,
        }

    def execute(
        self,
        *,
        paths: Sequence[Path],
        confirmation_id: str,
        member_ids: Mapping[str, str] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Re-plan, refuse on change, write the full credits' ids, isolating a failing file."""

        planned = self._plan(paths, member_ids)
        if planned["confirmation_id"] is None:
            raise ValueError("Nothing to rewrite; no file was written.")
        if confirmation_id != planned["confirmation_id"]:
            raise ValueError(
                "The files or their identifiers changed since the preview; nothing was written. "
                "Preview again."
            )
        files = cast(list[FileIdsPlan], planned["files"])
        settings = cast(UserSettings, planned["settings"])
        backup_root = cast(Path, planned["backup_root"])
        self._service._require_recovery_capacity(
            self._service._recovery_capacity(
                backup_root,
                planned_file_count=len(files),
                planned_bytes=sum(plan.size_bytes for plan in files),
            )
        )
        writer = PlexAgentFileIdsOperations(self._service)._writer()
        try:
            outcome = writer.write_isolating(
                files,
                backup_root,
                settings,
                progress,
                **chunked_write(self._service, "joint-credit-ids", is_cancelled),
            )
        except (MetadataMutationError, BulkMetadataMutationError) as exc:
            outcome = WriteOutcome(stop=stop_document(exc, recovery_required=False))
        written = outcome.written
        unwritten = len(outcome.failed_files) + len(outcome.not_written)
        bulk_id = written.get("bulk_operation_id")
        file_ids = list(written["file_operation_ids"])
        undo_id = bulk_id if isinstance(bulk_id, str) and bulk_id else (file_ids or [None])[0]
        status = "failed" if not written["files"] else "partial" if unwritten else "completed"
        return {
            "operation_id": uuid4().hex,
            "status": status,
            "message": None if outcome.stop is None else outcome.stop.get("message"),
            "files": written["files"],
            "file_count": len(written["files"]),
            "file_operation_ids": file_ids,
            "bulk_operation_id": bulk_id,
            **chunk_fields(outcome),
            **outcome.failure_details(),
            "refused": planned["refused"],
            "skipped_count": len(planned["skipped"]),
            "backup_retained": settings.backup_strategy == "full_file",
            "undo": {
                "available": bool(written["files"]) and settings.backup_strategy == "full_file",
                "operation": UNDO_OPERATION,
                "operation_id": undo_id,
                "kind": "bulk" if bulk_id else "single" if file_ids else None,
                "note": UNDO_NOTE,
            },
            "plex_note": (
                "Plex reads the changed files at its next scan; plex.check.resync then files the "
                "album under the joint credit's artist."
            ),
        }

    def undo(self, operation_id: str) -> dict[str, Any]:
        """Undo a repair: every chunk of a chunked run, newest first (0.8.23: one
        action, one Undo), else the one write ``operation_id`` names."""

        run = undo_run(self._service, operation_id, self._undo_chunk)
        return run if run is not None else self._undo_chunk(operation_id)

    def _undo_chunk(self, operation_id: str) -> dict[str, Any]:
        from beatneat.automation.release_id_operations import ReleaseIdOperations

        # Our run already walks the chunks. Restore just this receipt.
        document = ReleaseIdOperations(self._service)._undo_chunk(operation_id)
        return {**document, "operation": UNDO_OPERATION}


def classification(counts: Mapping[str, int], *, whole_credit_artist: int = 0) -> dict[str, Any]:
    """0.8.0: how the files 0.7.99 diagnosed ``id_names_one_member`` (a joint
    credit with fewer ids) split into real joint credits and credited names.

    0.8.1: ``whole_credit_artist``: how many of the joint credits one
    MusicBrainz artist carries whole (another artist than the stored id's)."""

    joint = int(counts.get("id_names_one_member", 0))
    credited = int(counts.get("credited_name", 0))
    unverified = int(counts.get("unverified", 0))
    return {
        "joint_credit": joint,
        "credited_name": credited,
        "unverified": unverified,
        "whole_credit_artist": int(whole_credit_artist),
        "line": (
            f"{joint + credited + unverified} file(s) whose album artist joins acts carry fewer "
            f"ids than acts: {joint} joint credit(s) missing members' ids"
            + (
                f" ({whole_credit_artist} of them carried whole by one MusicBrainz artist: "
                "likely that artist's id instead)"
                if whole_credit_artist
                else ""
            )
            + f", {credited} credited name(s) of one artist (nothing to rewrite), "
            f"{unverified} unverified."
        ),
    }


__all__ = [
    "AUDIT_OPERATION",
    "AUDIT_STATUSES",
    "EXECUTE_OPERATION",
    "PREVIEW_OPERATION",
    "SINGLE_ACT_REASONS",
    "SINGLE_ARTIST_CHECKS",
    "STATUS_MESSAGES",
    "UNDO_OPERATION",
    "CreditRules",
    "JointCreditIdsOperations",
    "classification",
]
