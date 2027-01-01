"""Compare two sets of rules on one bounded selection. Nothing here builds a write plan."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import duplicate_copies as copies
from beatneat.application.album_index import AlbumRules
from beatneat.application.album_name_parts import WholeAlbumRename, album_names_plan
from beatneat.application.audio_origins import AudioOrigins
from beatneat.application.audio_quality import QualityProfiles
from beatneat.application.contradiction_evidence import saved_recording_releases
from beatneat.application.cover_facts import CurrentFact, current_facts
from beatneat.application.credits_audit import WriteJournal
from beatneat.application.filename_rename import render_rename_path
from beatneat.application.path_readiness import filename_limits
from beatneat.application.plex_check import album_unit_key
from beatneat.application.release_policy import (
    original_album_display_title,
    original_album_rank_bonus,
    proposal_release_contexts,
)
from beatneat.config import UserSettings
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.audio_quality_repository import profile_key
from beatneat.db.duplicate_exclusion_repository import DuplicateExclusionStore
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderResultModel,
)
from beatneat.db.repositories import InventoryRecord, InventoryRepository, RootRepository
from beatneat.domain import duplicate_copies as rules
from beatneat.domain.artist_names import (
    PreferredSpellings,
    artist_spelling_key,
    chosen_spelling,
    is_multi_valued,
)
from beatneat.domain.audio_quality import QualityProfile
from beatneat.domain.curation_rules import preferred_spellings
from beatneat.domain.naming import NamingError
from beatneat.providers.musicbrainz import MusicBrainzRelease

MAX_TRACKS = 24
type Factory = sessionmaker[Session]
type Decision = dict[str, str] | None
type Recording = tuple[str, tuple[MusicBrainzRelease, ...]]


class _SavedProfiles(QualityProfiles):
    """Exclude the process memo, which may contain unsaved measurements."""

    def profile(self, path: str, size_bytes: int, modified_time_ns: int) -> QualityProfile | None:
        return self._current([(path, size_bytes, modified_time_ns)]).get(profile_key(path))


class _SavedHistory(copies.TagHistory):
    """Use recorded paths literally, without discovering Windows drive mappings."""

    def __init__(self, factory: Factory) -> None:
        super().__init__(factory, narrow=True)
        self._journal = WriteJournal()
        self._reviewed = set()


class _SavedRanking(copies.DuplicateCopiesAuditor):
    """Use the auditor's proof, grouping and ranking, stopping before removal planning."""

    def __init__(self, factory: Factory, settings: copies.AuditSettings) -> None:
        analysis = replace(settings.analysis, on_preview="off")
        super().__init__(
            factory,
            replace(
                settings,
                analysis=analysis,
                acoustic_match="off" if settings.acoustic_match == "off" else "stored",
            ),
            history=_SavedHistory(factory),
            origins=AudioOrigins(factory, stream_md5=lambda _: None),
        )
        if settings.quality.detailed:
            self.profiles = _SavedProfiles(factory, analysis)
        else:
            self._measured_profiles = _SavedProfiles(factory, analysis)

    def _sign(self, members: Sequence[copies.Member]) -> None:
        """No byte hashes or audio payload reads in a trial."""

    def _measure(self, member: copies.Member) -> None:
        """An unknown integrity verdict stays unknown."""

    def conclude(self, item: copies.GroupItem) -> None:
        """Do not inspect the winner or plan any removals or tag transfers."""

    def keepers(self, rows: list[copies.CopyRow]) -> list[dict[str, Any]] | None:
        # File headers would be needed for ambiguous codecs or possible video tracks.
        if any(
            row.family is None
            or row.family in rules.ASKED_FAMILIES
            or self.videos.may_hold_video(row)
            for row in rows
        ):
            return None
        for group in self.audit_cluster(rows):
            if (
                group.status == "copies"
                and len(group.members) == len(rows)
                and group.proof_kind in rules.REQUIRED_PROOF_KINDS[self.settings.required_proof]
            ):
                return [
                    {"record_id": member.row.record_id, "rule": member.ranked.decided_by}
                    for member in group.kept_members
                    if member.ranked is not None
                ]
        return None


def _eligible(factory: Factory, rows: list[copies.CopyRow]) -> bool:
    # A remembered exception cannot be cleared by rechecking bytes in this preview.
    keys: set[str | int] = {row.record_id for row in rows}
    keys.update(row.normalized_path for row in rows)
    return not any(
        pair.first.lookup_key in keys and pair.second.lookup_key in keys
        for pair in DuplicateExclusionStore(factory).snapshot()
    )


def _releases(factory: Factory, ids: set[int]) -> dict[int, Recording]:
    """Only the leading proposal's own recording, on the current file and fingerprint."""
    candidate, record = IdentificationCandidateModel, InventoryRecordModel
    run, result = IdentificationRunModel, ProviderResultModel
    statement = (
        select(record.id, result.payload, result.external_id, candidate.provider_release_id)
        .select_from(record)
        .join(run, run.id == record.current_identification_run_id)
        .join(candidate, candidate.identification_run_id == run.id)
        .join(result, result.identification_run_id == run.id)
        .where(
            record.id.in_(ids),
            run.inventory_record_id == record.id,
            run.source_size_bytes == record.size_bytes,
            run.source_modified_time_ns == record.modified_time_ns,
            run.fingerprint_id == record.current_fingerprint_id,
            run.status == "completed",
            candidate.inventory_record_id == record.id,
            candidate.rank == 1,
            candidate.status.in_(("proposed", "approved")),
            result.provider == "musicbrainz",
            result.result_kind == "recording",
            result.external_id == candidate.provider_recording_id,
        )
    )
    found: dict[int, Recording] = {}
    with factory() as session:
        for key, document, recording, release in session.execute(statement):
            if release and (saved := saved_recording_releases(document, recording, release)):
                found[key] = saved
    return found


def _decision(value: str | None, rule: str) -> Decision:
    return {"value": value, "rule": rule} if value else None


@dataclass
class _Trial:
    settings: UserSettings
    audit: copies.AuditSettings
    artists: PreferredSpellings
    picks: ArtistNameAuthorityStore
    groups: dict[str, int]
    names: WholeAlbumRename
    roots: list[Path]

    @classmethod
    def of(
        cls, factory: Factory, settings: UserSettings, paths: list[Path], roots: list[Path]
    ) -> "_Trial":
        # Keep album decisions separate from the other side and any active write plan.
        with album_names_plan(independent=True):
            names = WholeAlbumRename(factory, template=settings.naming_template, selected=paths)
        return cls(
            settings,
            copies.AuditSettings.from_user_settings(settings),
            PreferredSpellings.of(preferred_spellings(settings.artist_name_preferred_spellings)),
            ArtistNameAuthorityStore(factory),
            {},
            names,
            roots,
        )

    def _filename(self, record: InventoryRecord) -> Decision:
        # A trial can use saved scan roots, but cannot probe a drive or a Plex mapping.
        root = next((root for root in self.roots if record.path.is_relative_to(root)), None)
        if root is None:
            return None
        try:
            _, rendered = render_rename_path(
                record,
                names=self.names,
                naming_template=self.settings.naming_template,
                include_disc_when_single=self.settings.include_disc_when_single,
                library_root=root,
                limits=filename_limits(self.settings, root),
            )
        except (NamingError, TypeError, ValueError):
            return None
        return _decision(rendered.name, "template")

    def _artist(self, value: str | None) -> tuple[str | None, str]:
        if not value or is_multi_valued(value):
            return value, "tag"
        choice = chosen_spelling(
            [artist_spelling_key(value)], picks=self.picks.own_pick, preferred=self.artists
        )
        return (choice.name, choice.step) if choice else (value, "tag")

    def _cover(self, fact: CurrentFact | None) -> Decision:
        if fact is None:
            return None
        if fact.status == "no_picture":
            return _decision("missing", "embedded")
        if fact.picture is None:
            return None
        _, _, width, height, _ = fact.picture
        if not width or not height:
            return None
        small = AlbumRules.from_settings(self.settings).small_cover(min(width, height))
        return _decision("small" if small else "large_enough", "cover_size")

    def track(
        self,
        row: copies.CopyRow,
        record: InventoryRecord,
        recording: Recording | None,
        fact: CurrentFact | None,
    ) -> dict[str, Decision]:
        album, source = row.album, "tag"
        if recording:
            credit, releases = recording
            source = self.settings.original_album_policy
            ranked = proposal_release_contexts(
                releases,
                policy=self.settings.original_album_policy,
                current_album=row.album,
                recording_artist=credit,
            )
            # The recording score is constant here. Identification breaks equal scores
            # in policy order, after the artist-album bonus.
            album = None
            best = -1.0
            for item in ranked:
                name = original_album_display_title(
                    item.release, source=self.settings.album_title_source
                )
                score = original_album_rank_bonus(item.release, recording_artist=credit)
                if name.strip() not in {"", "-", "—"} and score > best:
                    album, best = name, score
        title = _decision(album, source)
        if title and recording:
            title["title_rule"] = self.settings.album_title_source
        artist, rule = self._artist(row.artist)
        owner, _ = self._artist(row.album_artist)
        projected = replace(record, artist=artist, album_artist=owner, album=album)
        # Number local units in selection order. The full key includes the source folder.
        unit = album_unit_key(row.folder_key, album, owner) if owner else None
        group = self.groups.setdefault(unit, len(self.groups) + 1) if unit else None
        return {
            "album": title,
            "artist": _decision(artist, rule),
            "cover": self._cover(fact),
            "filename": None if recording and not album else self._filename(projected),
            "plex": _decision(f"{group} · {owner} · {album}" if group else None, "album_unit"),
        }


def compare_rules(
    factory: Factory,
    record_ids: Sequence[int] | None,
    saved: UserSettings,
    changes: Mapping[str, object],
    *,
    stopped: Callable[[], bool] = lambda: False,
    progress: Callable[[int, int], None] | None = None,
    describe: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Project the same selected rows twice. Never substitute another row or a partial group."""
    if (
        not record_ids
        or len(record_ids) > MAX_TRACKS
        or any(type(key) is not int or not 0 < key < 2**63 for key in record_ids)
        or len(set(record_ids)) != len(record_ids)
    ):
        raise ValueError(f"Choose between 1 and {MAX_TRACKS} different Library tracks.")
    if set(changes).difference(UserSettings.model_fields):
        raise ValueError("The draft contains an unknown setting.")
    draft = UserSettings.model_validate({**saved.model_dump(), **changes})
    total = len(record_ids) + 2
    if stopped():
        return {}
    with factory() as session:
        records = InventoryRepository(session).get_by_ids(record_ids)
        roots = [root.path for root in RootRepository(session).list_roots() if root.available]
    roots.sort(key=lambda root: len(root.parts), reverse=True)
    paths = [record.path for record in records.values()]
    trials = {
        "saved": _Trial.of(factory, saved, paths, roots),
        "draft": _Trial.of(factory, draft, paths, roots),
    }
    rows = copies.load_rows(factory, paths=paths) if paths else []
    selected = {
        row.record_id: row
        for row in rows
        if (record := records.get(row.record_id)) is not None
        and (record.path, record.size_bytes, record.modified_time_ns)
        == (Path(row.path), row.size_bytes, row.modified_time_ns)
    }
    if stopped():
        return {}
    covers = current_facts(factory, set(selected))
    releases = _releases(factory, set(selected))
    tracks: list[dict[str, Any]] = []
    for done, key in enumerate(record_ids, 1):
        if stopped():
            return {}
        row = selected.get(key)
        item: dict[str, Any] = {"record_id": key, "path": row.path if row else None}
        for label, trial in trials.items():
            side = (
                trial.track(row, records[key], releases.get(key), covers.get(key)) if row else None
            )
            if side and describe:
                for field, decision in side.items():
                    if decision:
                        decision["rule"] = describe(decision["rule"])
                        if "title_rule" in decision:
                            decision["title_rule"] = describe(decision["title_rule"])
                        if field == "cover":
                            decision["value"] = describe(decision["value"])
            item[label] = side
        tracks.append(item)
        if progress:
            progress(done, total)
    complete = len(record_ids) == len(selected) == len(rows) and len(rows) >= 2
    rank = complete and not stopped() and _eligible(factory, rows)
    keepers = {}
    for done, (label, trial) in enumerate(trials.items(), len(record_ids) + 1):
        if stopped():
            return {}
        keepers[label] = _SavedRanking(factory, trial.audit).keepers(rows) if rank else None
        if describe:
            for copy in keepers[label] or []:
                copy["rule"] = describe(copy["rule"])
        if progress:
            progress(done, total)
    return {"tracks": tracks, "keepers": keepers}
