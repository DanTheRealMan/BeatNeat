"""The MusicBrainz release identity of a metadata write (0.7.50).

Every write that sets a file's album identity plans the file's MusicBrainz identifiers here
(``plan_write_release_identity``), from three inputs:

* the identifiers the file carries now (``audio/release_identity.read_musicbrainz_identifiers``);
* the approved candidate's MusicBrainz release context (``candidate_release_context``): its
  release, release group and recording ids when they are MusicBrainz UUIDs (a manual-values
  candidate keeps those of its ``release_candidate_id``; a written-twin candidate those of its
  twin), plus what the research evidence of the same identification run says about them: the
  recording's credited artist ids, and the release type, status and country of exactly that
  release (``provider_results``, MusicBrainz ``recording`` payloads);
* what the write changes: the album title and album-artist identity, the artist credit, and
  whether the approval kept the file's current album (then the candidate's release does not
  describe the written album).

The rules themselves are ``domain/release_identity.plan_release_identity``. The service's
manifest builder and the desktop's both call ``plan_write_release_identity``; the result's
``tags`` become ``ManagedID3Values.musicbrainz`` of the manifest (written and verified by the
metadata transaction; Undo restores the backup's bytes).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from os import PathLike
from pathlib import Path
from typing import Any, NamedTuple

from sqlalchemy import Engine, column, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql.elements import TextClause

from beatneat.application.release_album_credit import (
    payload_joint_album_artist,
    payload_release_credit_album_artist,
)
from beatneat.application.release_policy import (
    ARTIST_SOUNDTRACK_MARKER,
    JOINT_ALBUM_CREDIT_MARKER,
    MIXED_CREDIT_SOUNDTRACK_MARKER,
    VA_SOUNDTRACK_LEAD_ACT_MARKER,
)
from beatneat.application.worker_reads import writes_pending
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.db.models import IdentificationCandidateModel, ProviderResultModel
from beatneat.db.review_queue_values import QueueCandidateValues
from beatneat.db.review_release_projection import payload_digest, recording_projection
from beatneat.db.trigger_health import release_projections_trusted
from beatneat.db.writer_lease import WriterLeaseUnavailableError, started_lease
from beatneat.domain.album_title import album_title_key
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.release_identity import (
    VARIOUS_ARTISTS_ID,
    MusicBrainzIdentifiers,
    ReleaseContext,
    ReleaseIdentityPlan,
    album_artist_ids_from_credit,
    canonical_uuid,
    normalize_values,
    plan_release_identity,
)

type IdentifierReader = Callable[[str | PathLike[str]], MusicBrainzIdentifiers | None]

_VARIOUS_ARTISTS_KEY = artist_spelling_key("Various Artists")


def musicbrainz_id(value: str | None) -> str | None:
    """A canonical MusicBrainz UUID, or ``None`` for another provider's identifier."""

    if not isinstance(value, str) or len(value.strip()) != 36:
        return None
    return canonical_uuid(value) or _parse_musicbrainz_id(value.strip())


@lru_cache(maxsize=16_384)
def _parse_musicbrainz_id(value: str) -> str | None:
    try:
        return canonical_uuid(str(uuid.UUID(value)))
    except ValueError:
        return None


def recording_payload(
    session: Session, *, run_id: str | None, recording_id: str
) -> dict[str, Any] | None:
    """The MusicBrainz ``recording`` payload research stored for one recording.

    The candidate's own identification run first; else the most recent payload of that
    recording from any run (the ``(provider, external_id)`` index).
    """

    base = select(ProviderResultModel.payload).where(
        ProviderResultModel.provider == "musicbrainz",
        ProviderResultModel.result_kind == "recording",
        ProviderResultModel.external_id == recording_id,
    )
    queries = []
    if run_id:
        queries.append(base.where(ProviderResultModel.identification_run_id == run_id).limit(1))
    queries.append(base.order_by(ProviderResultModel.retrieved_at.desc()).limit(1))
    for query in queries:
        payload = session.scalar(query)
        if payload is None:
            continue
        document = _loads(payload)
        if document is not None:
            return document
    return None


class _AlbumArtistEvidence(NamedTuple):
    artist_credit: str | None
    title: str | None
    primary_type: str | None
    secondary_types: tuple[str, ...]
    joint_credit: str | None
    track_release_credit: str | None


@dataclass(frozen=True, slots=True)
class CandidateReleaseDocument:
    """The stored recording credits and exact release for one projected candidate."""

    candidate: IdentificationCandidateModel | QueueCandidateValues
    payload: dict[str, Any] | None
    entry: dict[str, Any] | None = None
    artist_evidence: _AlbumArtistEvidence | None = None

    @classmethod
    def from_payload(
        cls,
        candidate: IdentificationCandidateModel | QueueCandidateValues,
        payload: dict[str, Any] | None,
    ) -> CandidateReleaseDocument:
        entry = release_entry(payload, musicbrainz_id(candidate.provider_release_id))
        if entry is None or payload is None:
            return cls(candidate, None)
        credits = {key: payload.get(key) for key in ("artist_credit", "artist_identities")}
        return cls(candidate, credits, entry)

    def album_artist_key(self) -> tuple[object, ...]:
        """The release evidence that can change the album-artist plan."""

        markers = _release_summary_markers(self.candidate.query_summary or "")
        evidence = self.artist_evidence
        if evidence is None:
            evidence = _artist_evidence(self.payload, self.entry)
        return markers if evidence is None else markers + evidence


@lru_cache(maxsize=4096)
def _release_summary_markers(summary: str) -> tuple[bool, bool, bool]:
    folded = summary.casefold()
    return (
        JOINT_ALBUM_CREDIT_MARKER in summary,
        any(mark in folded for mark in _ACT_SOUNDTRACK_MARKS),
        _VA_ORIGINAL_SUMMARY in folded,
    )


def _artist_evidence(
    credit: dict[str, Any] | None, entry: dict[str, Any] | None
) -> _AlbumArtistEvidence | None:
    if entry is None:
        return None
    primary = _document_text(entry.get("primary_type"))
    kinds = tuple(kind for kind in entry.get("secondary_types") or () if isinstance(kind, str))
    # The queue plans against the album facts and credits the recording actually proves.
    # A different raw track credit can prove those same facts.
    is_album = primary is not None and primary.casefold() == "album"
    return _AlbumArtistEvidence(
        _document_text(entry.get("artist_credit")),
        _document_text(entry.get("title")),
        primary,
        kinds,
        payload_joint_album_artist(credit, entry) if is_album else None,
        payload_release_credit_album_artist(credit, entry) if is_album else None,
    )


def _document_text(value: object) -> str | None:
    return value if isinstance(value, str) else None


type _Candidate = IdentificationCandidateModel | QueueCandidateValues
type _ReleaseKey = tuple[str | None, str, str]
type _ProjectionRepair = tuple[str, str, bytes, str | None]

# Source updates and deletes discard the projection in the same transaction. Use the
# covering index for the recording identity and read payload pages only on a cache miss.
_OWN_RECORDINGS = text("""
    WITH recording_keys AS MATERIALIZED (
        SELECT p.rowid AS recording_rowid, p.id AS provider_id,
               p.identification_run_id, p.external_id,
               json_extract(wanted.value, '$[2]') AS release_id
        FROM json_each(:keys) AS wanted
        CROSS JOIN provider_results AS p INDEXED BY ix_review_recording_evidence
          ON p.identification_run_id = json_extract(wanted.value, '$[0]')
          AND p.external_id = json_extract(wanted.value, '$[1]')
          AND p.provider = 'musicbrainz' AND p.result_kind = 'recording'
        ORDER BY p.rowid
    )
    SELECT wanted.identification_run_id, wanted.external_id, wanted.release_id,
           wanted.provider_id, cached.document,
           CASE WHEN cached.provider_result_id IS NULL THEN (
               SELECT source.payload FROM provider_results AS source
               WHERE source.rowid = wanted.recording_rowid
           ) END
    FROM recording_keys AS wanted
    LEFT JOIN review_release_projections AS cached
        ON cached.provider_result_id = wanted.provider_id
        AND cached.release_id = wanted.release_id
        AND cached.rules_version = mp3_cleaner_review_projection_rules()
        AND :trust_cache
""").bindparams(trust_cache=True)
_LATEST_RECORDINGS = text("""
    WITH recording_keys AS MATERIALIZED (
        SELECT (
            SELECT latest.id
            FROM provider_results AS latest INDEXED BY ix_review_recording_evidence
            WHERE latest.external_id = json_extract(wanted.value, '$[1]')
              AND latest.provider = 'musicbrainz' AND latest.result_kind = 'recording'
            ORDER BY latest.retrieved_at DESC, latest.rowid LIMIT 1
        ) AS provider_id, json_extract(wanted.value, '$[1]') AS external_id,
           json_extract(wanted.value, '$[2]') AS release_id
        FROM json_each(:keys) AS wanted
    )
    SELECT NULL, wanted.external_id, wanted.release_id, wanted.provider_id, cached.document,
           CASE WHEN cached.provider_result_id IS NULL THEN (
               SELECT source.payload FROM provider_results AS source
               WHERE source.id = wanted.provider_id
           ) END
    FROM recording_keys AS wanted
    LEFT JOIN review_release_projections AS cached
        ON cached.provider_result_id = wanted.provider_id
        AND cached.release_id = wanted.release_id
        AND cached.rules_version = mp3_cleaner_review_projection_rules()
        AND :trust_cache
    WHERE wanted.provider_id IS NOT NULL
""").bindparams(trust_cache=True)
_REFRESH_PROJECTION = text("""
    INSERT INTO review_release_projections (
        provider_result_id, release_id, rules_version, payload_digest, document
    )
    SELECT p.id, :release_id, mp3_cleaner_review_projection_rules(), :digest, :document
    FROM provider_results AS p INDEXED BY sqlite_autoindex_provider_results_1
    WHERE p.id = :id AND mp3_cleaner_review_payload_digest(p.payload) = :digest
      AND EXISTS (
          SELECT 1 FROM review_current_release_evidence AS active
          WHERE active.provider_result_id = p.id AND active.release_id = :release_id
      )
    ON CONFLICT (provider_result_id, release_id) DO UPDATE
    SET payload_digest = excluded.payload_digest,
        rules_version = excluded.rules_version,
        document = excluded.document
""")


def _store_projection_repairs(session: Session, repairs: list[_ProjectionRepair]) -> None:
    if not repairs or writes_pending(session):
        return
    bind = session.get_bind()
    if not isinstance(bind, Engine):
        return
    lease = started_lease(bind)
    if lease is None or not lease.held:
        return
    try:
        with bind.begin() as connection:
            connection.execute(
                _REFRESH_PROJECTION,
                [
                    {"id": key, "release_id": release, "digest": digest, "document": doc}
                    for key, release, digest, doc in repairs
                ],
            )
    except (SQLAlchemyError, WriterLeaseUnavailableError):
        # Review can still use the authoritative fallback if the lease moved.
        return


@lru_cache(maxsize=16384)
def _compact_evidence(
    facts: str,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, _AlbumArtistEvidence | None]:
    # The selected release's evidence often repeats even though the source documents
    # differ. The queue treats these parsed values as read-only.
    credit, entry = json.loads(facts)
    return credit, entry, _artist_evidence(credit, entry)


def _release_documents(
    session: Session,
    statement: TextClause,
    pending: dict[_ReleaseKey, list[_Candidate]],
    documents: dict[str, CandidateReleaseDocument],
    repairs: list[_ProjectionRepair],
) -> None:
    if not pending:
        return
    bind = session.get_bind()
    trust_cache = release_projections_trusted(bind.engine)
    rows = session.execute(
        statement, {"keys": json.dumps(list(pending)), "trust_cache": trust_cache}
    ).yield_per(128)
    for run, recording, release, provider_id, facts, payload in rows:
        if facts is not None:
            credit, entry, evidence = _compact_evidence(facts)
        elif payload is not None:
            compact = recording_projection(payload, release)
            if trust_cache and len(repairs) < 128:
                repairs.append((provider_id, release, payload_digest(payload), compact))
            if compact is None:
                continue
            credit, entry, evidence = _compact_evidence(compact)
        else:
            continue
        for candidate in pending.pop((run, recording, release), ()):
            documents[candidate.id] = CandidateReleaseDocument(
                candidate, credit if entry is not None else None, entry, evidence
            )


def candidate_release_documents(
    session: Session, candidates: Sequence[_Candidate]
) -> dict[str, CandidateReleaseDocument]:
    """Read compact display evidence for each candidate's own recording, then its fallback."""
    documents: dict[str, CandidateReleaseDocument] = {}
    own: dict[_ReleaseKey, list[_Candidate]] = {}
    fallback: dict[_ReleaseKey, list[_Candidate]] = {}
    repairs: list[_ProjectionRepair] = []
    for candidate in candidates:
        recording = musicbrainz_id(candidate.provider_recording_id)
        release = musicbrainz_id(candidate.provider_release_id)
        run = candidate.identification_run_id
        if recording is None or release is None:
            documents[candidate.id] = CandidateReleaseDocument(candidate, None)
        elif run:
            own.setdefault((run, recording, release), []).append(candidate)
        else:
            fallback.setdefault((None, recording, release), []).append(candidate)
    _release_documents(session, _OWN_RECORDINGS, own, documents, repairs)
    for (_, recording, release), missing in own.items():
        fallback.setdefault((None, recording, release), []).extend(missing)
    _release_documents(session, _LATEST_RECORDINGS, fallback, documents, repairs)
    for missing in fallback.values():
        for candidate in missing:
            documents[candidate.id] = CandidateReleaseDocument(candidate, None)
    _store_projection_repairs(session, repairs)
    return documents


def _candidate_release_document(
    session: Session, candidate_id: str
) -> CandidateReleaseDocument | None:
    candidate = session.get(IdentificationCandidateModel, candidate_id)
    if candidate is None:
        return None
    recording_id = musicbrainz_id(candidate.provider_recording_id)
    payload = None
    if recording_id is not None and musicbrainz_id(candidate.provider_release_id) is not None:
        payload = recording_payload(
            session, run_id=candidate.identification_run_id, recording_id=recording_id
        )
    return CandidateReleaseDocument.from_payload(candidate, payload)


def _loads(payload: object) -> dict[str, Any] | None:
    if isinstance(payload, dict):
        return payload
    if not isinstance(payload, str):
        return None
    try:
        document = json.loads(payload)
    except (TypeError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def release_entry(payload: dict[str, Any] | None, release_id: str | None) -> dict[str, Any] | None:
    """The recording payload's entry for exactly this release."""

    if payload is None or release_id is None:
        return None
    for release in payload.get("releases") or ():
        if isinstance(release, dict) and musicbrainz_id(release.get("release_id")) == release_id:
            return release
    return None


def release_type(entry: dict[str, Any] | None) -> tuple[str, ...]:
    """Picard's release type: the primary type, then the secondary types, lowercase."""

    if entry is None:
        return ()
    primary = entry.get("primary_type")
    if not isinstance(primary, str) or not primary.strip():
        return ()
    values = [primary]
    values.extend(
        secondary for secondary in entry.get("secondary_types") or () if isinstance(secondary, str)
    )
    # "Mixtape/Street" reads back as two tokens from every tag (Picard's separators).
    return normalize_values("album_type", values)


def candidate_release_entry(session: Session, candidate_id: str) -> dict[str, Any] | None:
    """The stored MusicBrainz recording payload's entry for the candidate's release (0.7.69).

    Its ``primary_type``/``secondary_types`` (the release group's types) and, for research since
    0.7.69, its ``disambiguation``. ``None`` for a candidate without a MusicBrainz release and
    recording, or when research stored no payload of them. Read-only; nothing is fetched.
    """

    document = _candidate_release_document(session, candidate_id)
    return None if document is None else document.entry


# 0.7.92: research's summary of an original it credited to Various Artists, and
# the marks of a soundtrack research credited to the act itself.
_VA_ORIGINAL_SUMMARY = 'with album artist "various artists"'
_ACT_SOUNDTRACK_MARKS = tuple(
    marker.casefold()
    for marker in (
        ARTIST_SOUNDTRACK_MARKER,
        MIXED_CREDIT_SOUNDTRACK_MARKER,
        VA_SOUNDTRACK_LEAD_ACT_MARKER,
    )
)
_VARIOUS_ARTISTS_KEYS = frozenset({"various artists", "various artist", "various"})


def candidate_is_various_artists_release(
    session: Session,
    candidate_id: str,
    *,
    current_album_artist: str | None = None,
    document: CandidateReleaseDocument | None = None,
) -> bool:
    """Whether the candidate's release is a soundtrack or compilation credited to Various Artists
    (0.7.92; example: an Animal House candidate without an album artist wrote the
    performer, Otis Day and the Knights, as the album artist).

    True when research's summary says it took the original with album artist Various Artists,
    or the stored MusicBrainz payload of exactly that release is a Soundtrack or Compilation
    credited to Various Artists (research since 0.7.92 stores the release credit). For a payload
    stored before 0.7.92 (no credit) a Soundtrack or Compilation counts when the file's own album
    artist already says Various Artists. Never for a soundtrack research credited to the act
    (rulings e, i and ah). Read-only; nothing is fetched."""

    candidate = (
        document.candidate
        if document is not None
        else session.get(IdentificationCandidateModel, candidate_id)
    )
    if candidate is None:
        return False
    summary = (candidate.query_summary or "").casefold()
    if any(mark in summary for mark in _ACT_SOUNDTRACK_MARKS):
        return False
    if _VA_ORIGINAL_SUMMARY in summary:
        return True
    entry = (
        document.entry if document is not None else candidate_release_entry(session, candidate_id)
    )
    if entry is None:
        return False
    kinds = {
        str(kind).casefold() for kind in entry.get("secondary_types") or () if isinstance(kind, str)
    }
    if not kinds & {"soundtrack", "compilation"}:
        return False
    credit = entry.get("artist_credit")
    if isinstance(credit, str) and credit.strip():
        return " ".join(credit.split()).casefold() in _VARIOUS_ARTISTS_KEYS
    return " ".join((current_album_artist or "").split()).casefold() in _VARIOUS_ARTISTS_KEYS


def candidate_release_album_credit(
    session: Session, candidate_id: str, *, document: CandidateReleaseDocument | None = None
) -> str | None:
    """0.7.94 part B, A7: the candidate's release credit when its release is an
    artist album and the recording's credit is joint (Queen for Hot Space, "Under Pressure" by
    Queen & David Bowie), from the stored MusicBrainz payload; None otherwise, for a payload
    stored before 0.7.92 (no release credit) or a candidate without a MusicBrainz release. Never
    for a soundtrack research credited to the act (rulings e, i, ah). Read-only."""

    candidate = (
        document.candidate
        if document is not None
        else session.get(IdentificationCandidateModel, candidate_id)
    )
    if candidate is None:
        return None
    summary = (candidate.query_summary or "").casefold()
    if any(mark in summary for mark in _ACT_SOUNDTRACK_MARKS):
        return None
    document = document or _candidate_release_document(session, candidate_id)
    if document is None:
        return None
    if document.artist_evidence is not None:
        return document.artist_evidence.track_release_credit
    return payload_release_credit_album_artist(document.payload, document.entry)


# 0.7.96 (part A): release-group secondary types that are no artist album.
_NOT_ARTIST_ALBUM_TYPES = frozenset(
    {"compilation", "soundtrack", "dj-mix", "mixtape/street", "spokenword", "interview"}
)


def candidate_artist_album_release(
    session: Session, candidate_id: str, *, document: CandidateReleaseDocument | None = None
) -> tuple[str | None, str] | None:
    """0.7.96 part A: ``(credit, title)`` of the candidate's
    release when its stored MusicBrainz entry is an artist album, EP or single (no compilation,
    soundtrack or DJ-mix type) credited to an act, not Various Artists; the credit is None for a
    payload stored before 0.7.92 (no release credit). None otherwise (no entry, another kind of
    release). Read-only; nothing is fetched."""

    entry = (
        document.entry if document is not None else candidate_release_entry(session, candidate_id)
    )
    if entry is None:
        return None
    primary = entry.get("primary_type")
    if not isinstance(primary, str) or primary.casefold() not in {"album", "ep", "single"}:
        return None
    kinds = {
        str(kind).casefold() for kind in entry.get("secondary_types") or () if isinstance(kind, str)
    }
    if kinds & _NOT_ARTIST_ALBUM_TYPES:
        return None
    credit = entry.get("artist_credit")
    clean = " ".join(credit.split()) if isinstance(credit, str) else ""
    if clean.casefold() in _VARIOUS_ARTISTS_KEYS:
        return None
    title = entry.get("title")
    return (clean or None), (title if isinstance(title, str) else "")


def candidate_joint_album_credit(
    session: Session, candidate_id: str, *, document: CandidateReleaseDocument | None = None
) -> str | None:
    """0.7.95 (ruling cj): the joint credit of the candidate's joint album: the album
    artist research set under JOINT_ALBUM_CREDIT_MARKER, else the stored release entry's credit
    when MusicBrainz credits it to two or more artists (payloads since 0.7.95); None otherwise.
    Read-only."""

    candidate = (
        document.candidate
        if document is not None
        else session.get(IdentificationCandidateModel, candidate_id)
    )
    if candidate is None:
        return None
    if JOINT_ALBUM_CREDIT_MARKER in (candidate.query_summary or "") and candidate.album_artist:
        return str(candidate.album_artist)
    document = document or _candidate_release_document(session, candidate_id)
    if document is None:
        return None
    if document.artist_evidence is not None:
        return document.artist_evidence.joint_credit
    return payload_joint_album_artist(document.payload, document.entry)


def recording_evidence(
    session: Session, candidates: Sequence[IdentificationCandidateModel]
) -> dict[str, CandidateReleaseDocument]:
    """Fetch the same own-run and newest fallback recording as recording_payload."""
    wanted = [
        (c, recording) for c in candidates if (recording := musicbrainz_id(c.provider_recording_id))
    ]
    result = {c.id: CandidateReleaseDocument(c, None) for c in candidates}
    if not wanted:
        return result
    rows = session.execute(
        text("""
        SELECT json_extract(wanted.value,'$[0]'),
          (SELECT payload FROM provider_results
             WHERE provider='musicbrainz' AND result_kind='recording'
               AND external_id=json_extract(wanted.value,'$[1]')
               AND identification_run_id=json_extract(wanted.value,'$[2]') LIMIT 1),
          (SELECT payload FROM provider_results
             WHERE provider='musicbrainz' AND result_kind='recording'
               AND external_id=json_extract(wanted.value,'$[1]')
             ORDER BY retrieved_at DESC LIMIT 1)
        FROM json_each(:items) AS wanted
    """).columns(
            column("candidate_id"),
            column("own", ProviderResultModel.payload.type),
            column("fallback", ProviderResultModel.payload.type),
        ),
        {"items": json.dumps([(c.id, r, c.identification_run_id or None) for c, r in wanted])},
    )
    for cid, own, fallback in rows:
        payload = _loads(own)
        result[cid] = CandidateReleaseDocument(
            result[cid].candidate, payload if payload is not None else _loads(fallback)
        )
    return result


def candidate_release_context(
    session: Session,
    candidate_id: str,
    *,
    written_artist: str | None = None,
    written_album_artist: str | None = None,
    evidence: CandidateReleaseDocument | None = None,
) -> tuple[ReleaseContext | None, bool]:
    """The candidate's MusicBrainz release context and whether the written artist is its credit.

    ``None`` when the candidate names no MusicBrainz release, release group or recording (an
    Apple, Deezer, Discogs or Wikidata candidate, reviewer values without a release candidate).
    """

    candidate = (
        evidence.candidate
        if evidence is not None
        else session.get(IdentificationCandidateModel, candidate_id)
    )
    if candidate is None:
        return None, False
    release_id = musicbrainz_id(candidate.provider_release_id)
    release_group_id = musicbrainz_id(candidate.release_group_id)
    recording_id = musicbrainz_id(candidate.provider_recording_id)
    if release_id is None and release_group_id is None and recording_id is None:
        return None, False
    payload = (
        evidence.payload
        if evidence is not None
        else (
            None
            if recording_id is None
            else recording_payload(
                session, run_id=candidate.identification_run_id, recording_id=recording_id
            )
        )
    )
    entry = release_entry(payload, release_id)
    artist_ids: list[str] = []
    artist_keys: list[str] = []
    for identity in (payload or {}).get("artist_identities") or ():
        if not isinstance(identity, dict):
            continue
        artist = musicbrainz_id(identity.get("artist_id"))
        if artist is not None and artist not in artist_ids:
            artist_ids.append(artist)
        for name in (identity.get("credited_name"), identity.get("canonical_name")):
            if isinstance(name, str) and (key := artist_spelling_key(name)):
                artist_keys.append(key)
    credit = (payload or {}).get("artist_credit")
    credit_key = artist_spelling_key(credit if isinstance(credit, str) else None)
    written_key = artist_spelling_key(written_artist)
    matches_credit = bool(artist_ids) and bool(written_key) and written_key == credit_key
    album_artist_key = artist_spelling_key(written_album_artist)
    album_artist_ids = (
        (VARIOUS_ARTISTS_ID,)
        if album_artist_key and album_artist_key == _VARIOUS_ARTISTS_KEY
        else album_artist_ids_from_credit(tuple(artist_ids), artist_keys, album_artist_key)
    )
    status = entry.get("status") if entry is not None else None
    country = entry.get("country") if entry is not None else None
    context = ReleaseContext(
        release_id=release_id,
        release_group_id=release_group_id,
        recording_id=recording_id,
        artist_ids=tuple(artist_ids),
        artist_names=tuple(artist_keys),
        album_artist_ids=album_artist_ids if (release_id or release_group_id) else (),
        album_type=release_type(entry),
        album_status=status.strip().casefold() if isinstance(status, str) and status else None,
        release_country=(
            country.strip().upper()
            if isinstance(country, str)
            and 2 <= len(country.strip()) <= 3
            and country.strip().isalpha()
            else None
        ),
        release_title=_text(entry.get("title")) if entry is not None else None,
        release_group_title=_text(entry.get("release_group_title")) if entry else None,
        candidate_provider=candidate.provider,
        candidate_id=candidate.id,
    )
    return context, matches_credit


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def album_identity_changed(
    *,
    current_album: str | None,
    written_album: str | None,
    current_album_artist: str | None,
    written_album_artist: str | None,
) -> bool:
    """Whether a write moves the file to another album (title or album-artist identity).

    Spelling does not count ("Universal Mother" and "Universal mother" are one album); a missing
    current album artist is not a change of it (writes add the album artist they derive).
    """

    if album_title_key(current_album) != album_title_key(written_album):
        return True
    return bool(
        current_album_artist
        and written_album_artist
        and artist_spelling_key(current_album_artist) != artist_spelling_key(written_album_artist)
    )


def credit_changed(current: str | None, written: str | None) -> bool | None:
    """Whether an artist credit changes identity (``None`` when the file has none)."""

    if not current:
        return None
    return artist_spelling_key(current) != artist_spelling_key(written)


def plan_write_release_identity(
    session_factory: sessionmaker[Session],
    *,
    source: Path,
    candidate_id: str | None,
    current_album: str | None,
    current_album_artist: str | None,
    current_artist: str | None,
    written_album: str | None,
    written_album_artist: str | None,
    written_artist: str | None,
    album_kept: bool,
    reader: IdentifierReader = read_musicbrainz_identifiers,
    evidence: CandidateReleaseDocument | None = None,
) -> ReleaseIdentityPlan:
    """Plan the MusicBrainz identifiers of one metadata write (read-only).

    ``album_kept``: the approval kept the file's current album (a Review lock, or an approval
    that recorded the current album instead of the researched one): the candidate's release
    then does not describe the written album.
    """

    current = reader(source) or MusicBrainzIdentifiers()
    context: ReleaseContext | None = None
    matches_credit = False
    if candidate_id:
        with session_factory() as session:
            context, matches_credit = candidate_release_context(
                session,
                candidate_id,
                written_artist=written_artist,
                written_album_artist=written_album_artist,
                evidence=evidence,
            )
    return plan_release_identity(
        current,
        context=context,
        album_from_context=context is not None and context.has_release and not album_kept,
        album_changed=album_identity_changed(
            current_album=current_album,
            written_album=written_album,
            current_album_artist=current_album_artist,
            written_album_artist=written_album_artist,
        ),
        artist_changed=credit_changed(current_artist, written_artist),
        album_artist_changed=credit_changed(current_album_artist, written_album_artist),
        written_artist_matches_context=matches_credit,
        written_album_artist=written_album_artist,
    )


__all__ = [
    "album_identity_changed",
    "candidate_artist_album_release",
    "candidate_release_context",
    "candidate_release_entry",
    "credit_changed",
    "musicbrainz_id",
    "plan_write_release_identity",
    "recording_payload",
    "release_entry",
    "release_type",
]
