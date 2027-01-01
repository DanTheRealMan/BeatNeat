"""The content-class audit and the groupings of non-music content (0.7.96, part B).

Rules (cn)-(cu) (``domain/content_class``). Two read-only steps:

* :meth:`ContentClassAuditor.audit` (``library.content_classes.audit``) reads the inventory's
  tags, names and durations, classifies each file (``content_class.classify``), measures the
  audio of files the names leave open (``audio/content_signal``; ``content_class_detection`` =
  ``names_and_signal``, at most ``signal_limit`` files a call, files of ten minutes or less),
  names each clip's source and title (``content_class.source_of``, ruling cu) and, with the
  local speech hook enabled, transcribes untitled speech clips (``application/content_speech``;
  never a personal recording). Personal recordings are reported without their names: their path
  stays (it is the user's own file), the title and tags are left out.
* :meth:`ContentClassAuditor.groupings` (``library.content_classes.groupings``) turns classified
  files, or rows a reviewer supplies (class, source, title, the source's year), into the values
  rows rulings (co)-(cu) give (``content_class.plan_groupings``): ``values``, ``clear``,
  ``hold_reason``, the rulings applied. A source's first year comes from ``source_years``, else
  from Wikidata when ``lookup_source_years`` (films and TV or radio shows only), else none.

Nothing is written: the rows go to Review (``review.decisions.record``) or a tranche.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Final

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import gui_yield
from beatneat.application.content_speech import SpeechTranscriber, Transcript
from beatneat.application.parallel_work import ParallelStats, ordered_map
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import InventoryRecordModel
from beatneat.domain import content_class as cc
from beatneat.domain.placeholder_tags import generic_folder_names

DEFAULT_LIMIT: Final = 200
MAX_LIMIT: Final = 2_000
DEFAULT_SIGNAL_LIMIT: Final = 200
MAX_SIGNAL_LIMIT: Final = 2_000
MAX_SIGNAL_SECONDS: Final = 600.0
MAX_TRANSCRIPTS: Final = 100
_BATCH: Final = 500
# 0.8.35 (part QD): how often the names' verdicts look at a cancel.
_CANCEL_CHECK_EVERY: Final = 1024
# The classes whose source may carry a first year (ruling cp): films, TV and radio shows; ads
# and station carts span undatable years (examples: a beer commercial, a radio station's carts).
DATED_CLASSES: Final = frozenset({"clip", "sound_bite", "radio_bit", "tv_theme"})
# The classes whose untitled clips local speech recognition may transcribe.
SPEECH_CLASSES: Final = frozenset({"clip", "sound_bite", "radio_bit", "radio_promo", "commercial"})
_CONFIDENT_BANDS: Final = frozenset({"certain", "likely"})

SignalReader = Callable[[Path], cc.SignalFacts | None]
YearLookup = Callable[[str], int | None]


@dataclass(frozen=True, slots=True)
class ContentRecord:
    """One inventory row as the audit reads it."""

    record_id: int
    path: str
    title: str | None
    artist: str | None
    album: str | None
    album_artist: str | None
    genre: str | None
    date: str | None
    duration_seconds: float | None
    publisher: str | None
    real_release: bool
    fingerprint_state: str | None = None

    def facts(self, signal: cc.SignalFacts | None = None) -> cc.ContentFacts:
        return cc.ContentFacts(
            path=self.path,
            title=self.title,
            artist=self.artist,
            album=self.album,
            album_artist=self.album_artist,
            genre=self.genre,
            date=self.date,
            duration_seconds=self.duration_seconds,
            real_release=self.real_release,
            signal=signal,
        )


@dataclass(frozen=True, slots=True)
class ContentPolicy:
    detection: str = "names_and_signal"
    grouping: cc.GroupingPolicy = field(default_factory=cc.GroupingPolicy)
    # 0.8.x (unreleased; part Y): when a name's personal words count.
    personal_name_words: cc.PersonalNameWords = "untagged_only"
    # 0.8.59: the user's library container and intake folders (folded), which name no source.
    generic_names: frozenset[str] = frozenset()

    @property
    def personal_detection(self) -> bool:
        return self.grouping.personal != "off"


def content_policy(settings: UserSettings) -> ContentPolicy:
    """The settings of rulings (cn)-(cu)."""

    return ContentPolicy(
        detection=settings.content_class_detection,
        grouping=cc.GroupingPolicy(
            shape=settings.content_grouping_shape,
            min_clips=settings.content_grouping_min_clips,
            date=settings.content_grouping_date,
            comedy_genre=settings.content_comedy_genre,
            unidentified_artist=settings.content_unidentified_artist,
            no_artist_credit=settings.content_no_artist_credit,
            personal=settings.content_personal_recordings,
            clip_credit=settings.content_clip_credit,
        ),
        personal_name_words=getattr(settings, "content_personal_name_words", "untagged_only"),
        generic_names=frozenset(
            cc.fold(name)
            for name in generic_folder_names(
                getattr(settings, "library_container_folders", None),
                getattr(settings, "intake_folders", ()) or (),
            )
        ),
    )


def personal_recording_reasons(
    settings: UserSettings,
) -> Callable[[Any], tuple[str, ...]] | None:
    """The check research runs before it touches a file (ruling ct), or None when detection is
    off: the strong personal markers of an inventory record (an object with ``path``,
    ``title``, ``artist``, ``album``, ``album_artist`` and ``genre``). A settings object
    without the field (a partial stand-in) runs no check."""

    if getattr(settings, "content_personal_recordings", "off") == "off":
        return None
    # 0.8.x (unreleased; part Y): a name's personal words count only for an untagged file by
    # default (content_personal_name_words).
    name_words: cc.PersonalNameWords = getattr(
        settings, "content_personal_name_words", "untagged_only"
    )

    def reasons(record: Any) -> tuple[str, ...]:
        return cc.personal_markers(
            cc.ContentFacts(
                path=str(record.path),
                title=getattr(record, "title", None),
                artist=getattr(record, "artist", None),
                album=getattr(record, "album", None),
                album_artist=getattr(record, "album_artist", None),
                genre=getattr(record, "genre", None),
            ),
            name_words=name_words,
        )

    return reasons


def load_records(
    session_factory: sessionmaker[Session],
    *,
    paths: Sequence[Path] | None = None,
    folders: Sequence[Path] | None = None,
) -> list[ContentRecord]:
    """The inventory rows of ``paths`` or under ``folders``, or of the whole Library, sorted by
    path."""

    table = InventoryRecordModel.__table__
    columns = (
        table.c.id,
        table.c.path,
        table.c.normalized_path,
        table.c.title,
        table.c.artist,
        table.c.album,
        table.c.album_artist,
        table.c.genre,
        table.c.date,
        table.c.year,
        table.c.duration_seconds,
        table.c.publisher,
        table.c.recording_confidence_band,
        table.c.fingerprint_state,
    )
    rows: list[Any] = []
    with session_factory() as session:
        if paths is not None:
            wanted = list(dict.fromkeys(str(path) for path in paths))
            for start in range(0, len(wanted), _BATCH):
                batch = wanted[start : start + _BATCH]
                rows.extend(session.execute(select(*columns).where(table.c.path.in_(batch))))
        elif folders:
            clauses = []
            for folder in folders:
                prefix = str(folder).rstrip("\\/")
                for separator in ("\\", "/"):
                    clauses.append(table.c.path.like(f"{prefix}{separator}%"))
            rows.extend(session.execute(select(*columns).where(or_(*clauses))))
        else:
            # 0.9.10: your library (``db/inventory_scope``), not every row ever scanned.
            rows.extend(session.execute(select(*columns).where(*library_files(session))))
    records = [
        ContentRecord(
            record_id=int(row.id),
            path=str(row.path),
            title=row.title,
            artist=row.artist,
            album=row.album,
            album_artist=row.album_artist,
            genre=row.genre,
            date=row.date or (None if row.year is None else str(row.year)),
            duration_seconds=row.duration_seconds,
            publisher=row.publisher,
            real_release=str(row.recording_confidence_band or "") in _CONFIDENT_BANDS,
            fingerprint_state=row.fingerprint_state,
        )
        for row in rows
    ]
    return sorted(records, key=lambda record: record.path.casefold())


@dataclass(frozen=True, slots=True)
class ContentItem:
    """One classified file."""

    record: ContentRecord
    classification: cc.Classification
    source: str | None
    title: str | None
    signal: cc.SignalFacts | None = None
    transcript: Transcript | None = None
    untitled: bool = False

    def document(self) -> dict[str, Any]:
        personal = self.classification.personal
        document: dict[str, Any] = {
            "path": self.record.path,
            "content_class": self.classification.content_class,
            "reasons": list(self.classification.reasons),
            "personal": personal,
            "real_release": self.classification.real_release,
            "too_short_to_fingerprint": self.classification.too_short_to_fingerprint,
            "speech": self.classification.speech,
            "duration_seconds": self.record.duration_seconds,
            "fingerprint_state": self.record.fingerprint_state,
            "signal": None if self.signal is None else self.signal.document(),
            "untitled": self.untitled,
        }
        if personal:
            # Ruling ct: no name from a personal recording in any output.
            document["tags"] = None
            document["source"] = None
            document["title"] = None
            document["transcript"] = None
        else:
            document["tags"] = {
                "title": self.record.title,
                "artist": self.record.artist,
                "album": self.record.album,
                "album_artist": self.record.album_artist,
                "genre": self.record.genre,
                "date": self.record.date,
            }
            document["source"] = self.source
            document["title"] = self.title
            document["transcript"] = None if self.transcript is None else self.transcript.document()
        return document


def is_untitled(record: ContentRecord) -> bool:
    """No title tag, or one a recorder or ripper made up ("UNTITLED1", "Track 03")."""

    title = (record.title or "").strip()
    if not title or cc.is_generic_source(title):
        return True
    folded = cc.fold(title)
    return bool(
        folded.startswith(("untitled", "track ", "audio track", "new recording"))
        or (folded == cc.fold(cc.file_stem(record.path)) and " " not in folded)
    )


def wants_signal(record: ContentRecord, classification: cc.Classification) -> bool:
    """The names left the file open (music by default) and it is short enough to decode, or
    a short clip whose speech decides between a sound bite and a theme."""

    duration = record.duration_seconds
    if duration is not None and duration > MAX_SIGNAL_SECONDS:
        return False
    if classification.real_release:
        return False
    if classification.content_class == "music":
        untagged = not (record.artist or record.title)
        return untagged or (duration is not None and duration < 60.0)
    return classification.content_class in {"tv_theme", "clip"} and (
        duration is not None and duration < cc.SOUND_BITE_MAX_SECONDS
    )


@dataclass(frozen=True, slots=True)
class NamesVerdict:
    """What a file's names, tags and length alone decide (0.8.35, part QD): its class, its
    source and clip title, whether it is untitled and whether its audio would be measured."""

    classification: cc.Classification
    source: str | None
    title: str | None
    untitled: bool
    wants_signal: bool


def verdict_from_names(policy: ContentPolicy, record: ContentRecord) -> NamesVerdict:
    """One record's :class:`NamesVerdict`: a pure function of the record and the policy, so the
    whole library's are worked in worker processes (``application/parallel_work``)."""

    facts = record.facts()
    classification = cc.classify(
        facts,
        personal_detection=policy.personal_detection,
        personal_name_words=policy.personal_name_words,
        generic_names=policy.generic_names,
    )
    return NamesVerdict(
        classification=classification,
        source=cc.source_of(
            facts, clip_credit=policy.grouping.clip_credit, generic_names=policy.generic_names
        ),
        title=cc.clip_title(facts),
        untitled=is_untitled(record),
        wants_signal=wants_signal(record, classification),
    )


# What crosses to a worker process and back: plain tuples, which pickle in C (a frozen
# dataclass pickles through Python code for each object, as much work as classifying it).
_RecordFields = tuple[
    int, str, str | None, str | None, str | None, str | None, str | None, str | None,
    float | None, str | None, bool, str | None,
]  # fmt: skip
_VerdictFields = tuple[
    str, tuple[str, ...], bool, bool, bool, bool | None, str | None, str | None, bool, bool
]


def _record_fields(record: ContentRecord) -> _RecordFields:
    return (
        record.record_id,
        record.path,
        record.title,
        record.artist,
        record.album,
        record.album_artist,
        record.genre,
        record.date,
        record.duration_seconds,
        record.publisher,
        record.real_release,
        record.fingerprint_state,
    )


def verdict_fields(policy: ContentPolicy, fields: _RecordFields) -> _VerdictFields:
    """:func:`verdict_from_names` of a record's fields, as fields (worker processes)."""

    verdict = verdict_from_names(policy, ContentRecord(*fields))
    found = verdict.classification
    return (
        found.content_class,
        found.reasons,
        found.personal,
        found.too_short_to_fingerprint,
        found.real_release,
        found.speech,
        verdict.source,
        verdict.title,
        verdict.untitled,
        verdict.wants_signal,
    )


def _verdict(fields: _VerdictFields) -> NamesVerdict:
    return NamesVerdict(
        classification=cc.Classification(
            content_class=fields[0],
            reasons=fields[1],
            personal=fields[2],
            too_short_to_fingerprint=fields[3],
            real_release=fields[4],
            speech=fields[5],
        ),
        source=fields[6],
        title=fields[7],
        untitled=fields[8],
        wants_signal=fields[9],
    )


def _crosses_processes(value: object) -> bool:
    """Whether ``value`` (a reader) can be handed to a worker process."""

    import pickle  # nosec B403: only checks that a local reader can be pickled (dumps only)

    try:
        pickle.dumps(value)
    except Exception:
        return False
    return True


class ContentClassAuditor:
    """Classify files and plan their groupings; read-only."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        policy: ContentPolicy,
        *,
        signal_reader: SignalReader | None = None,
        transcriber: SpeechTranscriber | None = None,
        year_lookup: YearLookup | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        processes: int = 1,
        read_processes: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._policy = policy
        self._signal_reader = signal_reader
        self._transcriber = transcriber
        self._year_lookup = year_lookup
        self._is_cancelled = is_cancelled or (lambda: False)
        # 0.8.35 (part QD): the names' verdicts (and the measured files' audio, when the reader
        # can cross to a worker) are worked in up to ``processes`` worker processes.
        self._processes = max(1, int(processes))
        # The measured files' audio is read from the share: at most this many at once.
        self._read_processes = max(
            1, min(self._processes, self._processes if read_processes is None else read_processes)
        )
        self.parallel_stats = ParallelStats()

    # -- classification -------------------------------------------------------------------------

    def classify(
        self,
        records: Sequence[ContentRecord],
        *,
        signal_limit: int = DEFAULT_SIGNAL_LIMIT,
        transcribe: bool = False,
    ) -> tuple[list[ContentItem], dict[str, Any]]:
        """Classify ``records``; the second value says what was measured and why not.

        0.8.35 (part QD): what the names decide is worked out for every record first, in worker
        processes (about 0.5 ms of Python a file: 80 s for 146,000 files in one process), then
        the files are finished in order exactly as before: the same files measured (the first
        ``signal_limit`` the names leave open, their audio read side by side in worker processes
        when the reader can cross to one), the same classes, sources, titles and transcripts."""

        items: list[ContentItem] = []
        measured = 0
        signal_skipped = 0
        transcripts = 0
        transcript_problem: str | None = None
        speech_available = False
        if transcribe and self._transcriber is not None:
            availability = self._transcriber.availability()
            speech_available = availability.available
            if not speech_available:
                transcript_problem = availability.reason
        elif transcribe:
            transcript_problem = "Speech recognition of untitled clips is off."
        use_signal = (
            self._policy.detection == "names_and_signal" and self._signal_reader is not None
        )
        if self._policy.detection == "off":
            items = self._detection_off(records)
            records = ()
        verdicts = self._verdicts(records)
        measuring: list[int] = []
        if use_signal:
            for index, verdict in enumerate(verdicts):
                if not verdict.classification.personal and verdict.wants_signal:
                    if len(measuring) >= signal_limit:
                        break
                    measuring.append(index)
        measured_indices = frozenset(measuring)
        signals = self._signals([Path(records[index].path) for index in measuring])
        try:
            for index, verdict in enumerate(verdicts):
                if self._is_cancelled():
                    break
                record = records[index]
                classification = verdict.classification
                facts: cc.ContentFacts | None = None
                signal: cc.SignalFacts | None = None
                if use_signal and not classification.personal and verdict.wants_signal:
                    if index in measured_indices:
                        signal = next(signals)
                        measured += 1
                        if signal is not None:
                            facts = record.facts(signal)
                            classification = cc.classify(
                                facts,
                                personal_detection=self._policy.personal_detection,
                                personal_name_words=self._policy.personal_name_words,
                                generic_names=self._policy.generic_names,
                            )
                    else:
                        signal_skipped += 1
                transcript: Transcript | None = None
                transcriber = self._transcriber
                if (
                    speech_available
                    and transcriber is not None
                    and verdict.untitled
                    and cc.name_parts(record.path, record.title)[0] is None
                    and not classification.personal
                    and classification.content_class in SPEECH_CLASSES
                    and classification.speech is not False
                    and transcripts < MAX_TRANSCRIPTS
                ):
                    try:
                        transcript = transcriber.transcribe(Path(record.path))
                        transcripts += 1
                    except Exception as error:
                        transcript_problem = f"{type(error).__name__}: {error}"[:300]
                if facts is None:
                    source, title = verdict.source, verdict.title
                else:
                    source = cc.source_of(
                        facts,
                        clip_credit=self._policy.grouping.clip_credit,
                        generic_names=self._policy.generic_names,
                    )
                    title = cc.clip_title(facts)
                items.append(
                    ContentItem(
                        record=record,
                        classification=classification,
                        source=None if classification.personal else source,
                        title=None if classification.personal else title,
                        signal=signal,
                        transcript=transcript,
                        untitled=verdict.untitled,
                    )
                )
        finally:
            close = getattr(signals, "close", None)
            if close is not None:
                close()
        return items, {
            "signal_measured": measured,
            "signal_skipped_over_limit": signal_skipped,
            "signal_reader": "ffmpeg" if use_signal else None,
            "transcripts": transcripts,
            "speech_recognition": (
                "ready" if speech_available else (transcript_problem or "not requested")
            ),
        }

    def _detection_off(self, records: Sequence[ContentRecord]) -> list[ContentItem]:
        """``content_class_detection`` off: every file is music, or personal by its markers."""

        items: list[ContentItem] = []
        for record in records:
            if self._is_cancelled():
                break
            classification = cc.Classification(
                "music", ("Non-music content detection is off.",), real_release=record.real_release
            )
            personal = (
                cc.personal_markers(record.facts(), name_words=self._policy.personal_name_words)
                if self._policy.personal_detection
                else ()
            )
            if personal:
                classification = cc.Classification(
                    "personal", personal, personal=True, real_release=record.real_release
                )
            items.append(ContentItem(record, classification, None, record.title))
        return items

    def _verdicts(self, records: Sequence[ContentRecord]) -> list[NamesVerdict]:
        """Every record's :class:`NamesVerdict`, in order (until a cancel)."""

        verdicts: list[NamesVerdict] = []
        stream = ordered_map(
            partial(verdict_fields, self._policy),
            [_record_fields(record) for record in records],
            processes=self._processes,
            stats=self.parallel_stats,
            pause=gui_yield.pause_for_gui,
        )
        try:
            for fields in stream:
                verdicts.append(_verdict(fields))
                if len(verdicts) % _CANCEL_CHECK_EVERY == 0 and self._is_cancelled():
                    break
        finally:
            stream.close()
        return verdicts

    def _signals(self, paths: Sequence[Path]) -> Iterator[cc.SignalFacts | None]:
        """The audio measurements of ``paths``, in order, as they are asked for (in worker
        processes when the reader can cross to one)."""

        reader = self._signal_reader
        if reader is None or not paths:
            return iter(())
        processes = self._read_processes if _crosses_processes(reader) else 1
        return ordered_map(
            reader, paths, processes=processes, window=processes, minimum_items=2, shared_reads=True
        )

    @staticmethod
    def _wants_signal(record: ContentRecord, classification: cc.Classification) -> bool:
        return wants_signal(record, classification)

    # -- the audit ------------------------------------------------------------------------------

    def audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        folders: Sequence[Path] | None = None,
        classes: Iterable[str] | None = None,
        include_music: bool = False,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
        signal_limit: int = DEFAULT_SIGNAL_LIMIT,
        transcribe: bool = False,
    ) -> dict[str, Any]:
        """``library.content_classes.audit`` (read-only)."""

        _bounds(limit=limit, offset=offset, signal_limit=signal_limit, paths=paths)
        wanted = None if classes is None else set(classes)
        if wanted is not None and not wanted <= set(cc.CONTENT_CLASSES):
            raise ValueError(f"Unknown content classes: {sorted(wanted - set(cc.CONTENT_CLASSES))}")
        records = load_records(self._session_factory, paths=paths, folders=folders)
        items, measured = self.classify(records, signal_limit=signal_limit, transcribe=transcribe)
        counts = Counter(item.classification.content_class for item in items)
        selected = [
            item
            for item in items
            if (include_music or item.classification.content_class != "music")
            and (wanted is None or item.classification.content_class in wanted)
        ]
        page = selected[offset : offset + limit]
        return {
            "files_read": len(records),
            "counts": {name: counts.get(name, 0) for name in cc.CONTENT_CLASSES},
            "personal_recordings": counts.get("personal", 0),
            "too_short_to_fingerprint": sum(
                1 for item in items if item.classification.too_short_to_fingerprint
            ),
            "real_releases": sum(
                1
                for item in items
                if item.classification.real_release
                and item.classification.content_class in cc.GROUPED_CLASSES
            ),
            "count": len(selected),
            "offset": offset,
            "limit": limit,
            "items": [item.document() for item in page],
            "next_offset": offset + limit if offset + limit < len(selected) else None,
            "measured": measured,
            "settings": self._settings_document(),
            "next_step": {
                "operation": "library.content_classes.groupings",
                "arguments": {"paths": [item.record.path for item in page]},
            },
        }

    def _settings_document(self) -> dict[str, Any]:
        grouping = self._policy.grouping
        return {
            "content_class_detection": self._policy.detection,
            "content_grouping_shape": grouping.shape,
            "content_grouping_min_clips": grouping.min_clips,
            "content_grouping_date": grouping.date,
            "content_comedy_genre": grouping.comedy_genre,
            "content_unidentified_artist": grouping.unidentified_artist,
            "content_no_artist_credit": grouping.no_artist_credit,
            "content_personal_recordings": grouping.personal,
            "content_personal_name_words": self._policy.personal_name_words,
            "content_clip_credit": grouping.clip_credit,
        }

    # -- the groupings --------------------------------------------------------------------------

    def groupings(
        self,
        *,
        paths: Sequence[Path] | None = None,
        rows: Sequence[Mapping[str, Any]] | None = None,
        source_years: Mapping[str, int] | None = None,
        lookup_source_years: bool = False,
        signal_limit: int = DEFAULT_SIGNAL_LIMIT,
    ) -> dict[str, Any]:
        """``library.content_classes.groupings`` (read-only): the values rows of rulings
        (co)-(cu) for ``paths`` (classified by the audit) and/or reviewer ``rows``."""

        if not paths and not rows:
            raise ValueError("Name paths or rows to group.")
        _bounds(limit=1, offset=0, signal_limit=signal_limit, paths=paths)
        years = {cc.fold(name): _year(value, name) for name, value in (source_years or {}).items()}
        explicit = [_row_input(row) for row in rows or ()]
        explicit_paths = {item[0].path for item in explicit}
        inputs: list[cc.GroupingInput] = [item[0] for item in explicit]
        current_by_path = {item[0].path: item[1] for item in explicit}
        if paths:
            records = load_records(
                self._session_factory,
                paths=[path for path in paths if str(path) not in explicit_paths],
            )
            items, _measured = self.classify(records, signal_limit=signal_limit)
            for classified in items:
                record = classified.record
                inputs.append(
                    cc.GroupingInput(
                        path=record.path,
                        content_class=classified.classification.content_class,
                        title=classified.title,
                        source=classified.source,
                        current={
                            "date": record.date,
                            "genre": record.genre,
                            "album": record.album,
                            "album_artist": record.album_artist,
                            "artist": record.artist,
                        },
                        release_label=record.publisher,
                        real_release=classified.classification.real_release,
                    )
                )
            known = {record.path for record in records}
            missing = [str(path) for path in paths if str(path) not in known | explicit_paths]
        else:
            missing = []
        if explicit:
            records = load_records(
                self._session_factory, paths=[Path(path) for path in current_by_path]
            )
            for record in records:
                current_by_path[record.path] = {
                    "date": record.date,
                    "genre": record.genre,
                    "album": record.album,
                    "album_artist": record.album_artist,
                    "artist": record.artist,
                    **{k: v for k, v in current_by_path[record.path].items() if v is not None},
                }
            inputs = [
                item
                if item.path not in current_by_path
                else cc.GroupingInput(
                    path=item.path,
                    content_class=item.content_class,
                    title=item.title,
                    source=item.source,
                    current=current_by_path[item.path],
                    clip_key=item.clip_key,
                    source_year=item.source_year,
                    release_series=item.release_series,
                    release_label=item.release_label,
                    real_release=item.real_release,
                )
                for item in inputs
            ]
        looked_up: dict[str, int | None] = {}
        resolved: list[cc.GroupingInput] = []
        # Only a source with an album of its own takes a year (a mixed grouping has none).
        own = cc.own_album_sources(inputs, self._policy.grouping)
        for item in inputs:
            year = item.source_year
            if (
                year is None
                and item.source
                and item.content_class in DATED_CLASSES
                and cc.fold(item.source) in own
            ):
                key = cc.fold(item.source)
                if key in years:
                    year = years[key]
                elif lookup_source_years and self._year_lookup is not None:
                    if key not in looked_up:
                        try:
                            looked_up[key] = self._year_lookup(item.source)
                        except Exception:
                            looked_up[key] = None
                    year = looked_up[key]
            if item.content_class not in DATED_CLASSES:
                year = None
            resolved.append(
                cc.GroupingInput(
                    path=item.path,
                    content_class=item.content_class,
                    title=item.title,
                    source=item.source,
                    current=item.current,
                    clip_key=item.clip_key,
                    source_year=year,
                    release_series=item.release_series,
                    release_label=item.release_label,
                    real_release=item.real_release,
                )
            )
        planned = cc.plan_groupings(resolved, self._policy.grouping)
        documents = [row.document() for row in planned]
        held = [row for row in planned if row.hold_reason]
        return {
            "count": len(documents),
            "rows": documents,
            "albums": cc.distinct_sources(planned),
            "held": len(held),
            "clears": sum(1 for row in planned if row.clear),
            "missing_paths": missing,
            "source_years": {
                **{key: value for key, value in years.items()},
                **{key: value for key, value in looked_up.items() if value is not None},
            },
            "settings": self._settings_document(),
            "next_step": {
                "operation": "library.tranche.preview",
                "note": "Submit the rows with decision 'values' (values and clear) after review; "
                "personal recordings need a neutral title from the reviewer.",
            },
        }


def _bounds(*, limit: int, offset: int, signal_limit: int, paths: Sequence[Path] | None) -> None:
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be 1-{MAX_LIMIT}.")
    if offset < 0:
        raise ValueError("offset must be 0 or more.")
    if not 0 <= signal_limit <= MAX_SIGNAL_LIMIT:
        raise ValueError(f"signal_limit must be 0-{MAX_SIGNAL_LIMIT}.")
    if paths is not None and not paths:
        raise ValueError("Choose at least one file.")


def _year(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1850 <= value <= 2100:
        raise ValueError(f"The year of {name!r} must be 1850-2100.")
    return value


_ROW_KEYS: Final = frozenset(
    {
        "path",
        "content_class",
        "source",
        "title",
        "clip_key",
        "source_year",
        "release_series",
        "release_label",
        "real_release",
        "current",
    }
)


def _row_input(row: Mapping[str, Any]) -> tuple[cc.GroupingInput, dict[str, str | None]]:
    unknown = set(row) - _ROW_KEYS
    if unknown:
        raise ValueError(f"Unknown grouping row keys: {sorted(unknown)}")
    path = row.get("path")
    content_class = row.get("content_class")
    if not isinstance(path, str) or not path.strip():
        raise ValueError("A grouping row names its path.")
    if content_class not in cc.CONTENT_CLASSES:
        raise ValueError(f"A grouping row's content_class is one of {list(cc.CONTENT_CLASSES)}.")
    texts: dict[str, str | None] = {}
    for key in ("source", "title", "clip_key", "release_series", "release_label"):
        value = row.get(key)
        if value is not None and (not isinstance(value, str) or len(value) > 500):
            raise ValueError(f"A grouping row's {key} is text of at most 500 characters.")
        texts[key] = value.strip() or None if isinstance(value, str) else None
    year = row.get("source_year")
    if year is not None:
        year = _year(year, texts["source"] or path)
    current_raw = row.get("current") or {}
    if not isinstance(current_raw, Mapping):
        raise ValueError("A grouping row's current is an object of the file's values.")
    current = {
        str(key): (None if value is None else str(value)) for key, value in current_raw.items()
    }
    return (
        cc.GroupingInput(
            path=path,
            content_class=str(content_class),
            title=texts["title"],
            source=texts["source"],
            current=current,
            clip_key=texts["clip_key"],
            source_year=year,
            release_series=texts["release_series"],
            release_label=texts["release_label"],
            real_release=bool(row.get("real_release", False)),
        ),
        current,
    )


__all__ = [
    "DATED_CLASSES",
    "ContentClassAuditor",
    "ContentItem",
    "ContentPolicy",
    "ContentRecord",
    "content_policy",
    "is_untitled",
    "load_records",
    "personal_recording_reasons",
]
