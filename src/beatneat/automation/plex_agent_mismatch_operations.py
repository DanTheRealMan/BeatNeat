"""Plex agent matches of same-named acts: a read-only detector and a journaled, undoable fix.

0.7.97 part B. Example: Plex matched the local artist "The Other Ones" (the Grateful Dead
offshoot) to the Australian-German band of the same name, so Plex showed another act's
biography, photo and similar artists. The files say who they are: taggers write the
artists' MusicBrainz ids ("MusicBrainz Album Artist Id", "MusicBrainz Artist Id"), and Plex lists
the MusicBrainz id of an agent match among the artist item's external ids (``mbid://``).

* ``plex.artists.agent_mismatch.audit`` (read-only; ``plex_agent_mismatch_detection``): for the
  named artist items (``rating_keys``, ``names``) or one page of the library's agent-matched
  artists (``offset``, ``limit``), reads each item's agent guid and external ids, up to
  ``tag_reads`` of its files' MusicBrainz artist ids, and judges them
  (``domain/plex_agent_mismatch.judge``: ``mismatch``, ``mixed``, ``match_confirmed``,
  ``agent_ids_unknown``, ``files_unknown``, ``not_agent_matched``;
  ``plex_agent_mismatch_min_files``).
* ``plex.artists.agent_mismatch.preview`` (read-only) plans the fix of each ``mismatch`` under
  ``plex_agent_mismatch_fix``: ``match_or_unmatch`` (default) matches the artist to the agent entry
  Plex's Fix Match search lists whose MusicBrainz id is the files' (``candidates``), else unmatches
  it (Plex then shows the artist from its tags, without another act's metadata); ``unmatch``;
  ``report``. ``guids`` picks a listed candidate by hand. A confirmation id binds every plan.
* ``.execute`` journals each artist (``plex_agent_match_events``, migration 0078) with the guid,
  title and MusicBrainz ids it had, unmatches or matches it, reads it back (``FIXED`` /
  ``UNVERIFIED``; ``FAILED`` when Plex refused). ``.undo`` matches the artist to the guid it had
  again (Plex Web's Fix Match with that exact guid), verified (``UNDONE`` / ``UNDO_FAILED``).
  ``.journal`` lists the journal. Media files are never touched.

0.7.98 part B (example: Plex matched "The Other Ones" to the Australian-German band
221bdb79...; some of its files carried that same wrong id, so the preview refused
``match_confirmed`` and ignored the reviewer's ``guids`` choice of the right entry a4c13824...,
"American rock band formed by former Grateful Dead members"):

* ``plex_agent_match_reviewer_override`` = ``with_confirmation`` (default): a reviewer's ``guids``
  choice is planned whatever the verdict (``match_confirmed``, ``mixed``, ``files_unknown``,
  ``agent_ids_unknown``); the plan says ``overrides_verdict`` and the confirmation id binds the
  override (``mismatch_only``: the 0.7.97 refusal).
* ``plex_agent_match_identity_check`` = ``weigh`` (default): each Fix Match candidate is weighed
  against the files (``domain/plex_agent_identity``: its name against the artist's title and
  folders, its MusicBrainz disambiguation and areas against the files' folders and tags, its
  active years against the years they name; ``providers/musicbrainz_artist_profile``); a pick
  whose name is not the artist's is refused (``name_differs``); a targeted audit (``rating_keys``
  or ``names``) and a refused preview report ``identity_doubt`` when another same-named
  candidate fits the files better than the current match, with the ``guids`` preview to choose
  it. ``off``: names and descriptions are not weighed.
* ``plex_agent_match_file_ids`` = ``offer_rewrite`` (default): the plan lists the artist's files
  whose MusicBrainz artist id contradicts the chosen match (``file_ids.contradicting``) and names
  ``plex.artists.agent_mismatch.file_ids.preview``, which rewrites those ids through the metadata
  transaction (journaled, verified backup, Undo: ``automation/plex_agent_file_ids``);
  ``flag_only`` lists them; ``off`` reads no more files than the verdict needs.

0.7.99 (example: "The Other Ones" also held one track by the Australian-German band,
``The Other Ones - Holiday.mp3``, carrying its own act's id correctly; the offered rewrite would
have given it the offshoot's):

* ``plex_agent_match_same_name_acts`` = ``keep_apart`` (default): each contradicting file is
  weighed on its own (``automation/plex_agent_same_name``: its own id's act against the chosen
  match, by their MusicBrainz profiles and catalog titles against the file's folders, tags and
  date). Only files the chosen match fits better are offered (``file_ids.next_step``); a file its
  own id fits better is reported ``distinct_act_same_name`` (never offered; ``split_note``), even
  evidence ``identity_unknown`` (a reviewer may name either in ``include_paths``).
  ``rewrite_all``: 0.7.98's offer of every contradicting file.
* When MusicBrainz did not answer (``musicbrainz_lookup_problems``, or lookups off) the identity
  check is blind: the preview says ``identity_check: unavailable`` at the top, a candidate it could
  not look up shows ``unknown`` (never ``neutral``), and no rewrite is offered for files it could
  not judge.

0.8.0: with ``distinct_act_same_name`` files (the minority act) the plan offers a
reviewer the split under ``plex_agent_match_split_offer`` = ``offer`` (default; ``file_ids.
split_offer``, never the ``next_step``): the artist's files that carry no MusicBrainz artist id
are weighed like the contradicting ones (the minority's id against the chosen match); those the
chosen match fits better get its id through ``plex.artists.agent_mismatch.file_ids.preview`` with
``fill_missing_ids``, the minority keeps its own. Offered only when the check is not blind and the
majority outnumbers the minority; ``SPLIT_OFFER_NOTE`` says what Plex may do with the ids.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Final

from beatneat.application.plex_integration import (
    PlexAgentIdentity,
    PlexIntegrationError,
    PlexMatchCandidate,
)
from beatneat.audio.media import inspect_media
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.automation.plex_agent_same_name import (
    SPLIT_NOTE,
    SPLIT_OFFER_NOTE,
    FileContext,
    SameNameActCheck,
    partition,
)
from beatneat.db.plex_repair_journal import (
    PLEX_AGENT_MATCH_SPEC,
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.domain.not_in_library import NO_RECORD
from beatneat.domain.plex_agent_identity import (
    CandidateFacts,
    FilesContext,
    IdentityCheck,
    doubt,
    weigh,
)
from beatneat.domain.plex_agent_mismatch import VERDICTS, judge, musicbrainz_id

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_ARTISTS: Final = 256
MAX_LIMIT: Final = 500
MAX_TAG_READS: Final = 50
_UNDOABLE: Final = frozenset({"FIXED", "UNVERIFIED", "UNDO_FAILED"})
# 0.7.98 part B: how many of an artist's files a plan reads for the contradicting
# MusicBrainz ids, how many it lists, and how many give the identity check its context.
MAX_FILE_READS: Final = 300
MAX_LISTED_FILES: Final = 256
_CONTEXT_FILES: Final = 50
_CONTEXT_FOLDERS: Final = 3
# Verdicts a reviewer's guids choice may override (an unreadable artist never).
_OVERRIDABLE: Final = frozenset(
    {"match_confirmed", "mixed", "files_unknown", "agent_ids_unknown", "not_agent_matched"}
)


def _fold(value: str | None) -> str:
    return " ".join((value or "").casefold().split())


@dataclass(frozen=True, slots=True)
class _FileRecord:
    """0.7.98 part B: one of an artist's files as a plan reads it."""

    path: str
    album_artist_ids: tuple[str, ...]
    artist_ids: tuple[str, ...]
    folders: tuple[str, ...] = ()
    texts: tuple[str, ...] = ()
    dates: tuple[str, ...] = ()

    @property
    def ids(self) -> tuple[str, ...]:
        """The ids the verdict compares: the album-artist ids, else the artist ids."""

        return self.album_artist_ids or self.artist_ids


class PlexAgentMismatchOperations:
    """The detector, preview, execute, undo and journal (see the module)."""

    # Plex applies a match or an unmatch a moment after accepting it.
    verify_delays_seconds: ClassVar[tuple[float, ...]] = (0.0, 2.0, 5.0)

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _journal(self) -> RepairJournal:
        return RepairJournal(self._service.session_factory, PLEX_AGENT_MATCH_SPEC)

    # -- detection ------------------------------------------------------------------------------

    def _keys(
        self,
        client: Any,
        library_key: str,
        *,
        rating_keys: Sequence[str] | None,
        names: Sequence[str] | None,
        offset: int,
        limit: int,
    ) -> tuple[list[str], int | None]:
        """The artist items to judge, and how many agent-matched artists the library holds
        (when the whole library was listed)."""

        if rating_keys:
            return [str(key) for key in dict.fromkeys(rating_keys)], None
        artists = client.list_artists(library_key)
        if names:
            wanted = {_fold(name) for name in names}
            return [artist.rating_key for artist in artists if _fold(artist.title) in wanted], None
        matched = sorted(
            (artist for artist in artists if artist.agent_matched),
            key=lambda artist: int(artist.rating_key) if artist.rating_key.isdigit() else 0,
        )
        return [artist.rating_key for artist in matched[offset : offset + limit]], len(matched)

    def _files(
        self, client: Any, mapper: Any, rating_key: str, tag_reads: int
    ) -> tuple[list[tuple[str, tuple[str, ...]]], int]:
        """Up to ``tag_reads`` of the artist's files with the MusicBrainz artist ids each
        carries (album-artist ids, else artist ids), and how many tracks the artist holds."""

        records, track_count = self._file_records(client, mapper, rating_key, tag_reads)
        return [(record.path, record.ids) for record in records], track_count

    def _file_records(
        self,
        client: Any,
        mapper: Any,
        rating_key: str,
        limit: int,
        *,
        with_context: bool = False,
    ) -> tuple[list[_FileRecord], int]:
        """0.7.98 part B: up to ``limit`` of the artist's readable files, each with
        its album-artist and artist MusicBrainz ids (and, ``with_context``, the folder names and
        tag texts the identity check weighs, for the first files), and the artist's track
        count."""

        tracks = client.list_artist_tracks(rating_key)
        read: list[_FileRecord] = []
        for track in tracks:
            if len(read) >= limit:
                break
            local = mapper.to_windows(track.file_path)
            if local is None:
                continue
            path = Path(str(local))
            identifiers = read_musicbrainz_identifiers(path)
            if identifiers is None:
                continue
            texts: tuple[str, ...] = ()
            dates: tuple[str, ...] = ()
            if with_context and len(read) < _CONTEXT_FILES:
                metadata = inspect_media(path).metadata
                texts = tuple(
                    text for text in (metadata.album, metadata.album_artist, metadata.genre) if text
                )
                dates = tuple(text for text in (metadata.date,) if text)
            read.append(
                _FileRecord(
                    path=str(local),
                    album_artist_ids=tuple(identifiers.album_artist_ids),
                    artist_ids=tuple(identifiers.artist_ids),
                    folders=tuple(path.parent.parts[-_CONTEXT_FOLDERS:]),
                    texts=texts,
                    dates=dates,
                )
            )
        return read, len(tracks)

    def judge_artist(
        self, client: Any, mapper: Any, identity: PlexAgentIdentity, *, tag_reads: int
    ) -> dict[str, Any]:
        settings = self._service._settings()
        item: dict[str, Any] = {**identity.document()}
        if not identity.agent_matched:
            judgement = judge(
                agent_matched=False,
                agent_ids=(),
                file_ids=(),
                min_files=settings.plex_agent_mismatch_min_files,
            )
            return {**item, **judgement.document(), "files_read": 0}
        try:
            files, track_count = self._files(client, mapper, identity.rating_key, tag_reads)
        except PlexIntegrationError as error:
            return {**item, "verdict": "unreadable", "error": str(error)[:300], "files_read": 0}
        judgement = judge(
            agent_matched=True,
            agent_ids=identity.musicbrainz_ids,
            file_ids=[ids for _path, ids in files],
            min_files=settings.plex_agent_mismatch_min_files,
        )
        item.update(judgement.document())
        item.update(
            files_read=len(files),
            track_count=track_count,
            sample_paths=[path for path, _ids in files][:5],
        )
        if judgement.verdict == "mismatch":
            item["next_step"] = {
                "operation": "plex.artists.agent_mismatch.preview",
                "arguments": {"rating_keys": [identity.rating_key]},
            }
        return item

    # -- 0.7.98 part B: the identity check -----------------------------------------

    def _profiles(self) -> Any:
        """The MusicBrainz artist-profile lookups (``None``: online lookups or MusicBrainz off;
        tests replace ``AutomationService._musicbrainz_artist_profiles``)."""

        try:
            return self._service._musicbrainz_artist_profiles()
        except Exception:  # the check weighs names alone without MusicBrainz
            return None

    def _facts(
        self, profiles: Any, identifier: str | None, *, name: str | None, summary: str | None
    ) -> tuple[CandidateFacts, str | None]:
        """What MusicBrainz says about one entry (its id), else only its listed name; the
        lookup's error, if any."""

        profile = None
        problem: str | None = None
        if identifier and profiles is not None:
            try:
                profile = profiles.profile(identifier)
            except Exception as error:  # a failed lookup leaves the entry's name and summary
                problem = f"{type(error).__name__}: {error}"[:200]
        if profile is None:
            return (
                CandidateFacts(musicbrainz_id=identifier, name=name, disambiguation=summary),
                problem,
            )
        first, last = profile.years()
        return (
            CandidateFacts(
                musicbrainz_id=identifier,
                name=profile.name or name,
                disambiguation=profile.disambiguation or summary,
                country=profile.country,
                area=profile.area,
                begin_area=profile.begin_area,
                first_year=first,
                last_year=last,
            ),
            None,
        )

    @staticmethod
    def _context(records: Sequence[_FileRecord]) -> FilesContext:
        return FilesContext.of(
            folder_names=[folder for record in records for folder in record.folders],
            tag_texts=[text for record in records for text in record.texts],
            dates=[date for record in records for date in record.dates],
        )

    def _weigh_candidates(
        self,
        identity: PlexAgentIdentity,
        candidates: Sequence[PlexMatchCandidate],
        context: FilesContext,
        blind: set[str] | None = None,
    ) -> tuple[dict[str, IdentityCheck], IdentityCheck | None, list[str]]:
        """Each candidate's check (by guid), the current match's check and lookup problems;
        0.7.99: ``blind`` collects the guids MusicBrainz could not be asked about."""

        profiles = self._profiles()
        problems: list[str] = []
        checks: dict[str, IdentityCheck] = {}
        for candidate in candidates:
            facts, problem = self._facts(
                profiles,
                next(iter(candidate.musicbrainz_ids), None),
                name=candidate.name,
                summary=candidate.summary,
            )
            if problem:
                problems.append(problem)
                if blind is not None:
                    blind.add(candidate.guid)
            checks[candidate.guid] = weigh(facts, artist_title=identity.title, context=context)
        current: IdentityCheck | None = checks.get(identity.guid or "")
        current_id = next(iter(identity.musicbrainz_ids), None)
        if current is None and current_id:
            facts, problem = self._facts(profiles, current_id, name=identity.title, summary=None)
            if problem:
                problems.append(problem)
            current = weigh(facts, artist_title=identity.title, context=context)
        return checks, current, problems

    def _identity_doubt(
        self,
        client: Any,
        mapper: Any,
        identity: PlexAgentIdentity,
        records: Sequence[_FileRecord] | None = None,
    ) -> dict[str, Any] | None:
        """``identity_doubt`` of an agent-matched artist (see the module), else None."""

        if not identity.agent_matched or not identity.title:
            return None
        try:
            candidates = client.match_candidates(identity.rating_key, title=identity.title)
            if records is None:
                records, _count = self._file_records(
                    client, mapper, identity.rating_key, _CONTEXT_FILES, with_context=True
                )
        except (PlexIntegrationError, ValueError):
            return None
        checks, current, problems = self._weigh_candidates(
            identity, candidates, self._context(records)
        )
        if problems and not any(check.score > 0 for check in checks.values()):
            # 0.7.99: MusicBrainz did not answer; no doubt can be weighed.
            return None
        others = [
            check
            for guid, check in checks.items()
            if guid != identity.guid
            and not (check.musicbrainz_id and check.musicbrainz_id in identity.musicbrainz_ids)
        ]
        better = doubt(current, others)
        if better is None:
            return None
        guid = next(guid for guid, check in checks.items() if check is better)
        return {
            "current": None if current is None else current.document(),
            "better": better.document(),
            "candidate_guid": guid,
            "message": (
                f"Another entry named {better.name!r} fits the files better than the current "
                "match: " + "; ".join(better.reasons) + ". The files' own MusicBrainz ids may be "
                "the wrong act's; choose the entry with guids (the confirmation binds it)."
            ),
            "next_step": {
                "operation": "plex.artists.agent_mismatch.preview",
                "arguments": {
                    "rating_keys": [identity.rating_key],
                    "guids": {identity.rating_key: guid},
                },
            },
        }

    def audit(
        self,
        *,
        rating_keys: Sequence[str] | None = None,
        names: Sequence[str] | None = None,
        verdicts: Sequence[str] | None = None,
        offset: int = 0,
        limit: int = 50,
        tag_reads: int = 8,
    ) -> dict[str, Any]:
        """``plex.artists.agent_mismatch.audit`` (read-only; see the module)."""

        if rating_keys is not None and len(rating_keys) > MAX_ARTISTS:
            raise ValueError(f"rating_keys names 1-{MAX_ARTISTS} artists.")
        if not 1 <= int(limit) <= MAX_LIMIT:
            raise ValueError(f"limit is 1-{MAX_LIMIT}.")
        if int(offset) < 0:
            raise ValueError("offset is 0 or more.")
        if not 1 <= int(tag_reads) <= MAX_TAG_READS:
            raise ValueError(f"tag_reads is 1-{MAX_TAG_READS}.")
        if verdicts is not None and not set(verdicts) <= {*VERDICTS, "unreadable"}:
            raise ValueError(f"verdicts holds values of: {', '.join(VERDICTS)}, unreadable.")
        service = self._service
        settings, client, mapper = service._configured_plex()
        detection = settings.plex_agent_mismatch_detection
        if detection == "off":
            return {
                "read_only": True,
                "detection": detection,
                "items": [],
                "count": 0,
                "note": "Plex agent matches of same-named acts is off.",
            }
        started = time.monotonic()
        keys, total = self._keys(
            client,
            str(settings.plex_library_key),
            rating_keys=rating_keys,
            names=names,
            offset=int(offset),
            limit=int(limit),
        )
        identities = client.read_agent_identities(keys) if keys else ()
        # 0.7.98 part B: a targeted audit weighs the same-named candidates too.
        targeted = bool(rating_keys or names)
        weighing = targeted and settings.plex_agent_match_identity_check == "weigh"
        items = []
        for identity in identities:
            item = self.judge_artist(client, mapper, identity, tag_reads=int(tag_reads))
            if weighing and item["verdict"] not in {"mismatch", "not_agent_matched", "unreadable"}:
                doubted = self._identity_doubt(client, mapper, identity)
                if doubted is not None:
                    item["identity_doubt"] = doubted
                    item.setdefault("next_step", doubted["next_step"])
            items.append(item)
        counts: dict[str, int] = {}
        for item in items:
            counts[str(item["verdict"])] = counts.get(str(item["verdict"]), 0) + 1
        listed = [item for item in items if verdicts is None or item["verdict"] in verdicts]
        return {
            "read_only": True,
            "detection": detection,
            "items": listed,
            "count": len(listed),
            "counts": dict(sorted(counts.items())),
            "identity_doubts": sum(1 for item in items if item.get("identity_doubt")),
            "artists_checked": len(items),
            "agent_matched_artists": total,
            "offset": int(offset),
            "limit": int(limit),
            "next_offset": (
                int(offset) + int(limit)
                if total is not None and int(offset) + int(limit) < total
                else None
            ),
            "settings": {
                "plex_agent_mismatch_detection": detection,
                "plex_agent_mismatch_min_files": settings.plex_agent_mismatch_min_files,
                "plex_agent_mismatch_fix": settings.plex_agent_mismatch_fix,
                "plex_agent_match_identity_check": settings.plex_agent_match_identity_check,
            },
            "identity_check": (
                "weighed"
                if weighing
                else "targeted audits only (name rating_keys or names)"
                if settings.plex_agent_match_identity_check == "weigh"
                else "off"
            ),
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "media_changed": False,
        }

    # -- preview --------------------------------------------------------------------------------

    def preview(
        self, rating_keys: Sequence[str], *, guids: Mapping[str, str] | None = None
    ) -> dict[str, Any]:
        """``plex.artists.agent_mismatch.preview`` (read-only): each mismatch's fix; 0.7.98: a
        reviewer's ``guids`` choice overrides another verdict (see the module)."""

        if not 1 <= len(rating_keys) <= MAX_ARTISTS:
            raise ValueError(f"rating_keys names 1-{MAX_ARTISTS} artists.")
        chosen = {str(key): str(value) for key, value in (guids or {}).items()}
        service = self._service
        settings, client, mapper = service._configured_plex()
        mode = settings.plex_agent_mismatch_fix
        override = settings.plex_agent_match_reviewer_override
        identities = {
            identity.rating_key: identity
            for identity in client.read_agent_identities([str(key) for key in rating_keys])
        }
        plans: list[dict[str, Any]] = []
        for key in dict.fromkeys(str(value) for value in rating_keys):
            identity = identities.get(key)
            if identity is None:
                plans.append({"rating_key": key, "status": "refused", "reason": "not_found"})
                continue
            item = self.judge_artist(client, mapper, identity, tag_reads=MAX_TAG_READS)
            verdict = str(item["verdict"])
            pick = chosen.get(key)
            if verdict != "mismatch":
                if pick and verdict in _OVERRIDABLE and override == "with_confirmation":
                    plans.append(
                        self._plan(
                            client,
                            mapper,
                            identity,
                            item,
                            mode=mode,
                            chosen=pick,
                            overriding=verdict,
                        )
                    )
                    continue
                refusal: dict[str, Any] = {**item, "status": "refused", "reason": verdict}
                if pick and verdict in _OVERRIDABLE:
                    refusal["override_refused"] = (
                        "The choice of Plex match applies only when the current match is "
                        "wrong. Plex agent match: reviewer's choice can also allow picks in "
                        "other cases."
                    )
                elif (
                    verdict in _OVERRIDABLE and settings.plex_agent_match_identity_check == "weigh"
                ):
                    doubted = self._identity_doubt(client, mapper, identity)
                    if doubted is not None:
                        refusal["identity_doubt"] = doubted
                        refusal["next_step"] = doubted["next_step"]
                plans.append(refusal)
                continue
            plans.append(self._plan(client, mapper, identity, item, mode=mode, chosen=pick))
        ready = [plan for plan in plans if plan["status"] == "ready"]
        # 0.7.99: a blind identity check is said at the top.
        blind_check = any(
            plan.get("identity_check") == "unavailable"
            or (plan.get("file_ids") or {}).get("identity_check") == "unavailable"
            for plan in plans
        )
        return {
            "identity_check": (
                "unavailable"
                if blind_check
                else "weighed"
                if settings.plex_agent_match_identity_check == "weigh"
                else "off"
            ),
            **(
                {
                    "identity_check_note": (
                        "MusicBrainz did not answer. The preview lists candidates with "
                        "unknown identity and leaves files it could not judge out of the "
                        "rewrite. Preview again when MusicBrainz answers."
                    )
                }
                if blind_check
                else {}
            ),
            "artists": plans,
            "count": len(plans),
            "ready_count": len(ready),
            "overrides": sum(1 for plan in ready if plan.get("overrides_verdict")),
            "settings": {
                "plex_agent_mismatch_fix": mode,
                "plex_agent_match_reviewer_override": override,
                "plex_agent_match_identity_check": settings.plex_agent_match_identity_check,
                "plex_agent_match_file_ids": settings.plex_agent_match_file_ids,
                "plex_agent_match_same_name_acts": settings.plex_agent_match_same_name_acts,
                "plex_agent_match_catalog_titles": settings.plex_agent_match_catalog_titles,
            },
            "confirmation_id": _confirmation(ready) if ready else None,
            "executable": bool(ready),
            "media_changed": False,
        }

    def _plan(
        self,
        client: Any,
        mapper: Any,
        identity: PlexAgentIdentity,
        item: dict[str, Any],
        *,
        mode: str,
        chosen: str | None,
        overriding: str | None = None,
    ) -> dict[str, Any]:
        settings = self._service._settings()
        weighing = settings.plex_agent_match_identity_check == "weigh"
        file_ids_mode = settings.plex_agent_match_file_ids
        files_id = item.get("files_musicbrainz_id")
        candidates: tuple[PlexMatchCandidate, ...] = ()
        search_error: str | None = None
        if (mode == "match_or_unmatch" or chosen) and identity.title:
            try:
                candidates = client.match_candidates(identity.rating_key, title=identity.title)
            except (PlexIntegrationError, ValueError) as error:
                search_error = str(error)[:300]
        # 0.7.98 part B: the files the plan weighs and checks (bounded).
        records: list[_FileRecord] = []
        records_error: str | None = None
        if weighing or file_ids_mode != "off":
            try:
                records, _count = self._file_records(
                    client,
                    mapper,
                    identity.rating_key,
                    MAX_FILE_READS if file_ids_mode != "off" else _CONTEXT_FILES,
                    with_context=weighing,
                )
            except PlexIntegrationError as error:
                records_error = str(error)[:300]
        checks: dict[str, IdentityCheck] = {}
        lookup_problems: list[str] = []
        blind: set[str] = set()
        if weighing and candidates:
            checks, _current, lookup_problems = self._weigh_candidates(
                identity, candidates, self._context(records), blind
            )
            if lookup_problems:
                # 0.7.99: the check as a whole is blind; no candidate is "neutral".
                blind.update(checks)
        verified = [
            candidate
            for candidate in candidates
            if files_id and files_id in candidate.musicbrainz_ids
        ]
        plan: dict[str, Any] = {
            **item,
            "candidates": [
                {
                    **candidate.document(),
                    "verified": candidate in verified,
                    **(
                        {
                            "identity": _identity_document(
                                checks[candidate.guid], blind=candidate.guid in blind
                            )
                        }
                        if candidate.guid in checks
                        else {}
                    ),
                }
                for candidate in candidates
            ],
        }
        if overriding is not None:
            plan["overrides_verdict"] = overriding
            plan["override_note"] = (
                "The reviewer's choice overrides this finding. Confirmation applies to that choice."
            )
        if search_error:
            plan["candidate_search_error"] = search_error
        if records_error:
            plan["files_error"] = records_error
        if lookup_problems:
            plan["musicbrainz_lookup_problems"] = lookup_problems[:5]
            # 0.7.99: a blind check gives no verdict ("neutral" would mislead).
            plan["identity_check"] = "unavailable"
        if mode == "report" and not chosen:
            return {**plan, "status": "report", "action": "report"}
        if chosen:
            picked = next((candidate for candidate in candidates if candidate.guid == chosen), None)
            if picked is None:
                return {**plan, "status": "refused", "reason": "guid_not_listed", "guid": chosen}
            check = checks.get(picked.guid)
            if check is not None and check.verdict == "name_differs":
                return {
                    **plan,
                    "status": "refused",
                    "reason": "name_differs",
                    "guid": chosen,
                    "message": (
                        f"The chosen entry is named {picked.name!r}. An agent match of a "
                        f"same-named act must keep the name {identity.title!r} or use one "
                        f"of its folder names."
                    ),
                }
            return self._with_file_ids(
                {
                    **plan,
                    "status": "ready",
                    "action": "match",
                    "target_guid": picked.guid,
                    "target_name": picked.name or identity.title,
                    "target_musicbrainz_id": next(iter(picked.musicbrainz_ids), None),
                    "chosen_by": "guids",
                    **(
                        {"target_identity": _identity_document(check, blind=picked.guid in blind)}
                        if check is not None
                        else {}
                    ),
                },
                identity,
                records,
                file_ids_mode,
            )
        if mode == "match_or_unmatch" and verified:
            picked = verified[0]
            return self._with_file_ids(
                {
                    **plan,
                    "status": "ready",
                    "action": "match",
                    "target_guid": picked.guid,
                    "target_name": picked.name or identity.title,
                    "target_musicbrainz_id": next(iter(picked.musicbrainz_ids), None),
                    "chosen_by": "musicbrainz_id",
                },
                identity,
                records,
                file_ids_mode,
            )
        return self._with_file_ids(
            {**plan, "status": "ready", "action": "unmatch", "target_guid": None},
            identity,
            records,
            file_ids_mode,
        )

    def _with_file_ids(
        self,
        plan: dict[str, Any],
        identity: PlexAgentIdentity,
        records: Sequence[_FileRecord],
        mode: str,
    ) -> dict[str, Any]:
        """0.7.98 part B: the files whose MusicBrainz artist id contradicts the
        chosen match (``file_ids``) and the rewrite that corrects them. 0.7.99: each such file
        is weighed on its own under ``plex_agent_match_same_name_acts`` = ``keep_apart``."""

        if mode == "off":
            return plan
        target = musicbrainz_id(plan.get("target_musicbrainz_id"))
        replaced = [value for value in identity.musicbrainz_ids if value != target]
        contradicting: list[dict[str, Any]] = []
        wrong_ids: dict[str, int] = {}
        for record in records:
            ids = {
                clean
                for value in (*record.album_artist_ids, *record.artist_ids)
                if (clean := musicbrainz_id(value))
            }
            if target is not None:
                wrong = sorted(value for value in ids if value in replaced)
                if target in ids or not wrong:
                    continue
            else:
                wrong = sorted(value for value in ids if value in replaced)
                if not wrong:
                    continue
            for value in wrong:
                wrong_ids[value] = wrong_ids.get(value, 0) + 1
            contradicting.append(
                {
                    "path": record.path,
                    "album_artist_ids": list(record.album_artist_ids),
                    "artist_ids": list(record.artist_ids),
                    "contradicting_ids": wrong,
                }
            )
        document: dict[str, Any] = {
            "mode": mode,
            "target_musicbrainz_id": target,
            "replaced_musicbrainz_ids": replaced,
            "files_read": len(records),
            "count": len(contradicting),
            "contradicting": contradicting[:MAX_LISTED_FILES],
            "contradicting_ids": dict(sorted(wrong_ids.items())),
        }
        offered = contradicting
        settings = self._service._settings()
        same_name = settings.plex_agent_match_same_name_acts
        document["same_name_acts"] = same_name
        if contradicting and target is not None and same_name == "keep_apart":
            # 0.7.99: never rewrite a minority act's own id.
            checker = SameNameActCheck(
                self._profiles(),
                catalog_titles=settings.plex_agent_match_catalog_titles == "compare",
            )
            for entry in contradicting[:MAX_LISTED_FILES]:
                judged = checker.check(
                    FileContext.read(entry["path"]),
                    own_ids=entry["contradicting_ids"],
                    target_id=target,
                    artist_title=identity.title,
                )
                entry["identity"] = judged.document()
            offered, distinct, unknown = partition(contradicting[:MAX_LISTED_FILES])
            wrong_ids = {}
            for entry in offered:
                for value in entry["contradicting_ids"]:
                    wrong_ids[value] = wrong_ids.get(value, 0) + 1
            document.update(
                identity_check=(
                    "unavailable" if checker.blind_checks or not checker.available else "weighed"
                ),
                rewrite_count=len(offered),
                distinct_act_count=len(distinct),
                identity_unknown_count=len(unknown),
                distinct_acts=[entry["path"] for entry in distinct],
                identity_unknown=[entry["path"] for entry in unknown],
            )
            if checker.problems:
                document["musicbrainz_lookup_problems"] = checker.problems[:5]
            if distinct:
                document["split_note"] = SPLIT_NOTE
                # 0.8.0: the split, a reviewer's choice.
                if settings.plex_agent_match_split_offer == "offer" and mode == "offer_rewrite":
                    document["split_offer"] = self._split_offer(
                        checker,
                        records,
                        distinct,
                        rewritten=len(offered),
                        target=target,
                        artist_title=identity.title,
                    )
            if distinct or unknown:
                document["include_note"] = (
                    "The preview leaves out files by a different act of the same name and "
                    "files whose act could not be identified. A reviewer who finds an "
                    "incorrect ID can explicitly include those files in the next preview."
                )
        if offered and target is not None and mode == "offer_rewrite":
            document["next_step"] = {
                "operation": "plex.artists.agent_mismatch.file_ids.preview",
                "arguments": {
                    "paths": [entry["path"] for entry in offered[:MAX_LISTED_FILES]],
                    "from_musicbrainz_ids": sorted(wrong_ids),
                    "to_musicbrainz_id": target,
                },
                "note": (
                    "Rewrite these files' MusicBrainz artist ids to the chosen match's "
                    "(metadata transaction: journal, verified backup, Undo) after the match is "
                    "fixed, so the next agent-match check reads the right act."
                ),
            }
        elif contradicting and target is None:
            document["note"] = (
                "The plan unmatches the artist: these files carry the replaced match's "
                "MusicBrainz id and no listed entry names the right one, so nothing can be "
                "written for them yet."
            )
        return {**plan, "file_ids": document}

    @staticmethod
    def _split_offer(
        checker: SameNameActCheck,
        records: Sequence[_FileRecord],
        distinct: Sequence[Mapping[str, Any]],
        *,
        rewritten: int,
        target: str,
        artist_title: str | None,
    ) -> dict[str, Any]:
        """0.8.0: the majority act's id for the majority's files that carry none
        (``file_ids.split_offer``; see the module), or why it is not offered. The majority is
        the files carrying the chosen match's id, the ``rewritten`` ones the plan offers to
        correct, and the files without an id the chosen match fits better."""

        minority = sorted(
            {value for entry in distinct for value in entry.get("contradicting_ids") or ()}
        )
        minority_paths = {str(entry["path"]) for entry in distinct}
        carrying = sum(
            1
            for record in records
            if target
            in {
                clean
                for value in (*record.album_artist_ids, *record.artist_ids)
                if (clean := musicbrainz_id(value))
            }
        )
        without = [
            record
            for record in records
            if not record.album_artist_ids
            and not record.artist_ids
            and record.path not in minority_paths
        ][:MAX_LISTED_FILES]
        fits: list[dict[str, Any]] = []
        unknown: list[dict[str, Any]] = []
        other: list[dict[str, Any]] = []
        blind = False
        for record in without:
            judged = checker.check(
                FileContext.read(record.path),
                own_ids=minority,
                target_id=target,
                artist_title=artist_title,
            )
            blind = blind or judged.blind
            entry = {"path": record.path, "identity": judged.document()}
            if judged.verdict == "rewrite":
                fits.append(entry)
            elif judged.verdict == "distinct_act_same_name":
                other.append(entry)
            else:
                unknown.append(entry)
        document: dict[str, Any] = {
            "chosen_by": "reviewer",
            "majority_musicbrainz_id": target,
            "minority_musicbrainz_ids": minority,
            "minority_count": len(distinct) + len(other),
            "majority_count": carrying + rewritten + len(fits),
            "files_without_ids": len(without),
            "fits_majority": [entry["path"] for entry in fits],
            "identity_unknown": [entry["path"] for entry in unknown],
            "fits_minority": [entry["path"] for entry in other],
            "checks": [*fits, *unknown, *other],
            "note": SPLIT_OFFER_NOTE,
        }
        reason: str | None = None
        if blind:
            reason = (
                "MusicBrainz did not answer for every file (identity check blind): the split is "
                "not offered; preview again when it answers."
            )
        elif not fits:
            reason = "No file without a MusicBrainz artist id fits the majority act better."
        elif carrying + rewritten + len(fits) <= len(distinct) + len(other):
            reason = "The chosen match's files do not outnumber the other act's: no majority."
        if reason is not None:
            return {**document, "offered": False, "reason": reason}
        return {
            **document,
            "offered": True,
            "operation": "plex.artists.agent_mismatch.file_ids.preview",
            "arguments": {
                "paths": [entry["path"] for entry in fits],
                "from_musicbrainz_ids": minority,
                "to_musicbrainz_id": target,
                "fill_missing_ids": True,
            },
        }

    # -- execute --------------------------------------------------------------------------------

    def execute(
        self,
        rating_keys: Sequence[str],
        *,
        confirmation_id: str,
        guids: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """``plex.artists.agent_mismatch.execute``: each ready fix of an unchanged preview."""

        current = self.preview(rating_keys, guids=guids)
        if not current["executable"] or current["confirmation_id"] != confirmation_id:
            raise ValueError("The confirmation does not match the current agent-match preview.")
        service = self._service
        _settings, client, _mapper = service._configured_plex()
        run = uuid.uuid4().hex
        journal = self._journal()
        results: list[dict[str, Any]] = []
        for plan in current["artists"]:
            if plan["status"] != "ready":
                continue
            key = str(plan["rating_key"])
            fix_id = uuid.uuid4().hex
            journal.append(
                NewJournalEvent(
                    fix_id,
                    "STARTED",
                    run,
                    key,
                    f"{plan['action'].title()} {plan.get('title')!r}: its agent match names "
                    "another act than its files.",
                    {
                        "title": plan.get("title"),
                        "previous_guid": plan.get("guid"),
                        "previous_musicbrainz_ids": plan.get("agent_musicbrainz_ids"),
                        "files_musicbrainz_id": plan.get("files_musicbrainz_id"),
                        "action": plan["action"],
                        "target_guid": plan.get("target_guid"),
                        "target_name": plan.get("target_name"),
                        # 0.7.98 part B: a reviewer's override and the files whose
                        # MusicBrainz artist id contradicts the chosen match.
                        "target_musicbrainz_id": plan.get("target_musicbrainz_id"),
                        "chosen_by": plan.get("chosen_by"),
                        "overrides_verdict": plan.get("overrides_verdict"),
                        "contradicting_files": (plan.get("file_ids") or {}).get("count"),
                    },
                )
            )
            try:
                if plan["action"] == "match":
                    service._run_plex_mutation(
                        client.match_item,
                        key,
                        guid=str(plan["target_guid"]),
                        name=str(plan.get("target_name") or plan.get("title") or ""),
                    )
                else:
                    service._run_plex_mutation(client.unmatch_item, key)
            except (PlexIntegrationError, ValueError) as error:
                journal.append(
                    NewJournalEvent(
                        fix_id, "FAILED", run, key, f"Plex refused the fix: {error}"[:300]
                    )
                )
                results.append({"fix_id": fix_id, "rating_key": key, "state": "FAILED"})
                continue
            verification = self._verify(client, key, plan)
            state = "FIXED" if verification["verified"] else "UNVERIFIED"
            journal.append(
                NewJournalEvent(
                    fix_id,
                    state,
                    run,
                    key,
                    "Plex shows the artist as its files say."
                    if state == "FIXED"
                    else "Plex accepted the fix but reads back another match.",
                    verification,
                )
            )
            result: dict[str, Any] = {
                "fix_id": fix_id,
                "rating_key": key,
                "action": plan["action"],
                "state": state,
                "verification": verification,
            }
            if plan.get("overrides_verdict"):
                result["overrides_verdict"] = plan["overrides_verdict"]
            file_ids = plan.get("file_ids") or {}
            if file_ids.get("count"):
                # 0.7.98 part B: the files still carrying the replaced match's id.
                result["file_ids"] = {
                    "count": file_ids.get("count"),
                    "contradicting_ids": file_ids.get("contradicting_ids"),
                    "next_step": file_ids.get("next_step"),
                }
            results.append(result)
        counts: dict[str, int] = {}
        for result in results:
            counts[str(result["state"])] = counts.get(str(result["state"]), 0) + 1
        return {
            "run_id": run,
            "results": results,
            "counts": counts,
            "journal": {
                "operation": "plex.artists.agent_mismatch.journal",
                "arguments": {"run_id": run},
            },
            "undo": {"operation": "plex.artists.agent_mismatch.undo", "arguments": {"run_id": run}},
            "media_changed": False,
        }

    def _read(self, client: Any, key: str) -> PlexAgentIdentity | None:
        try:
            found = client.read_agent_identities([key])
        except PlexIntegrationError:
            return None
        return found[0] if found else None

    def _verify(self, client: Any, key: str, plan: Mapping[str, Any]) -> dict[str, Any]:
        identity: PlexAgentIdentity | None = None
        verified = False
        attempts = 0
        for delay in type(self).verify_delays_seconds:
            if delay:
                time.sleep(delay)
            attempts += 1
            identity = self._read(client, key)
            if identity is None:
                continue
            if plan["action"] == "unmatch":
                verified = not identity.agent_matched
            elif plan.get("overrides_verdict"):
                # 0.7.98 part B: an override's files may carry the replaced
                # match's id, so only the chosen entry (its guid or MusicBrainz id) verifies it.
                target_id = plan.get("target_musicbrainz_id")
                verified = identity.guid == plan.get("target_guid") or bool(
                    target_id and target_id in identity.musicbrainz_ids
                )
            else:
                files_id = plan.get("files_musicbrainz_id")
                verified = identity.guid == plan.get("target_guid") or bool(
                    files_id and files_id in identity.musicbrainz_ids
                )
            if verified:
                break
        return {
            "verified": verified,
            "attempts": attempts,
            "now": None if identity is None else identity.document(),
        }

    # -- the journal and the undo ---------------------------------------------------------------

    def journal(self, *, run_id: str | None = None, limit: int = 200) -> dict[str, Any]:
        entries = self._journal().list_recent(limit=limit, run_id=run_id)
        return {
            "entries": [entry.document() for entry in entries],
            "count": len(entries),
            "runs": self._journal().runs(limit=20),
        }

    def undo(
        self, *, fix_ids: Sequence[str] | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """``plex.artists.agent_mismatch.undo``: match each artist to the guid it had."""

        if (not fix_ids) == (run_id is None):
            raise ValueError("Name fix_ids or a run_id.")
        journal = self._journal()
        entries: list[JournalEntry] = []
        if run_id is not None:
            entries = list(journal.run_entries(run_id))
        else:
            for value in fix_ids or ():
                validate_hex_id(value, "A fix id")
                found = journal.entry(value)
                if found is not None:
                    entries.append(found)
        if not entries:
            raise ValueError(NO_RECORD)
        _settings, client, _mapper = self._service._configured_plex()
        results: list[dict[str, Any]] = []
        for entry in entries:
            if entry.state not in _UNDOABLE:
                results.append({"fix_id": entry.entry_id, "state": entry.state, "undone": False})
                continue
            previous = entry.started.get("previous_guid")
            title = entry.started.get("title")
            problem: str | None = None
            if not previous or not title:
                problem = "the artist had no agent guid or title to restore"
            else:
                try:
                    self._service._run_plex_mutation(
                        client.match_item, entry.scope, guid=str(previous), name=str(title)
                    )
                except (PlexIntegrationError, ValueError) as error:
                    problem = str(error)[:300]
            identity = None if problem else self._read(client, entry.scope)
            if problem is None and (identity is None or identity.guid != previous):
                problem = "Plex reads back another match than the one the artist had"
            state = "UNDO_FAILED" if problem else "UNDONE"
            journal.append(
                NewJournalEvent(
                    entry.entry_id,
                    state,
                    entry.run_id,
                    entry.scope,
                    problem or "The artist has its former agent match again.",
                    {"now": None if identity is None else identity.document()},
                )
            )
            results.append({"fix_id": entry.entry_id, "state": state, "problem": problem})
        return {"results": results, "count": len(results), "media_changed": False}


def _identity_document(check: IdentityCheck, *, blind: bool) -> dict[str, Any]:
    """0.7.99: a candidate's check; one MusicBrainz could not be asked about shows
    ``unknown`` instead of ``neutral`` (a blind check is no verdict)."""

    document = check.document()
    if blind:
        document["blind"] = True
        if document["verdict"] == "neutral":
            document["verdict"] = "unknown"
    return document


def _confirmation(plans: Sequence[Mapping[str, Any]]) -> str:
    bound = [
        {
            "rating_key": plan["rating_key"],
            "guid": plan.get("guid"),
            "action": plan.get("action"),
            "target_guid": plan.get("target_guid"),
            "files_musicbrainz_id": plan.get("files_musicbrainz_id"),
            # 0.7.98 part B: a reviewer's override and the contradicting files.
            "overrides_verdict": plan.get("overrides_verdict"),
            "contradicting": sorted(
                str(entry.get("path"))
                for entry in (plan.get("file_ids") or {}).get("contradicting") or []
            ),
            # 0.7.99: which of them are another act's own (never offered).
            "distinct_acts": sorted((plan.get("file_ids") or {}).get("distinct_acts") or []),
        }
        for plan in plans
    ]
    payload = json.dumps(bound, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = ["MAX_ARTISTS", "PlexAgentMismatchOperations"]
