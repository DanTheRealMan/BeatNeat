"""Why one copy of a song stays and the others go, for the panel on Duplicates (0.9.10).

Pure functions over the saved comparison (``library.duplicates.audit``) and the removal plan
(``library.duplicates.remove.preview``). Every sentence and picture comes from the recorded facts:
the step that decided (``deciding_stage``), the copy a removed one loses to (``successor_path``),
the measured quality and the ranking's rounds. The English sentences saved with them
(``kept_because``, ``quality_reason``) are never read here. Without a fact the panel says less.

:data:`STAGES` names every step that can decide, with its sentences and its picture.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Final, Literal

from beatneat.domain import audio_quality as aq
from beatneat.domain.duplicate_albums import path_key
from beatneat.domain.duplicate_copies import OTHER_FOLDERS
from beatneat.domain.source_damage import DURATION_HEADER_CODE, TRUNCATED_FRAME_CODE
from beatneat.messages import Message, display_number
from beatneat.ui import messages_duplicates as ticks
from beatneat.ui import review_messages as msg
from beatneat.ui.duplicate_ranking_text import sound_text, step_value

# The copies shown at first; "Show N more copies" shows the rest.
FIRST_COPIES: Final = 5

Icon = Literal["keep", "yours", "album", "remove"]
_Record = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Evidence:
    """What decided, as a picture: two bars from zero on one scale, or two values."""

    kind: Literal["bars", "values"]
    this: str
    other: str
    # The length of each bar, of 0 to 1.
    this_share: float = 0.0
    other_share: float = 0.0
    this_note: str = ""
    other_note: str = ""


@dataclass(frozen=True, slots=True)
class WhyCopy:
    """One copy in the panel."""

    path: str
    icon: Icon
    title: str
    place: str
    badge: str = ""
    reason: str = ""
    evidence: Evidence | None = None
    # The whole row as one readable text.
    spoken: str = ""


@dataclass(frozen=True, slots=True)
class WhyStep:
    """One step of the comparison. A copy that left has no value in the later steps."""

    label: str
    result: str
    values: tuple[str, ...] = ()
    out: frozenset[int] = frozenset()
    # Whether the step ran and every copy was alike, let copies go, or was not needed.
    state: Literal["same", "out", "open"] = "same"


@dataclass(frozen=True, slots=True)
class WhyRound:
    """The copies that were compared for one kept copy, the kept one first."""

    heading: str
    names: tuple[str, ...]
    paths: tuple[str, ...]
    marks: tuple[str, ...]
    kept: int
    steps: tuple[WhyStep, ...]


@dataclass(frozen=True, slots=True)
class WhyView:
    """The panel's content."""

    title: str
    lead: str = ""
    kept: tuple[WhyCopy, ...] = ()
    removed: tuple[WhyCopy, ...] = ()
    rounds: tuple[WhyRound, ...] = ()
    # Over the steps (another rule had the last word) and under them (a copy nobody faced).
    steps_note: str = ""
    captions: tuple[str, ...] = ()
    reasons: Mapping[str, str] = field(default_factory=dict)

    def reason(self, path: str) -> str:
        return self.reasons.get(copy_key(path), "")


# -- one copy ----------------------------------------------------------------------------------


def copy_key(path: str) -> str:
    """One file's key, as Windows compares names: "Maße.mp3" and "Masse.mp3" are two files."""

    return path_key(path) if path else ""


def _mapping(value: object) -> _Record:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[_Record]:
    """A saved comparison has lists; one that was never saved has tuples."""

    found = value if isinstance(value, list | tuple) else ()
    return [item for item in found if isinstance(item, Mapping)]


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if 0 < value < 1e12 else None


def _parts(path: str) -> tuple[str, ...]:
    return (PurePosixPath(path) if path.startswith("/") else PureWindowsPath(path)).parts


def _shown(path: str, folders: int = 2) -> str:
    parts = _parts(path)
    inner = [part for part in parts[:-1] if part not in {"\\", "/"} and not part.endswith(":\\")]
    return " / ".join((*inner[len(inner) - min(folders, len(inner)) :], *parts[-1:]))


class Copy:
    """The recorded facts of one copy. The removal plan names the decision, the comparison
    (``audit``) may know more about the sound."""

    def __init__(self, member: _Record, audit: _Record | None = None) -> None:
        self.member = member
        self.audit: _Record = audit or {}
        self.path = str(member.get("path") or "")
        self.key = copy_key(self.path)
        quality = _mapping(member.get("quality"))
        measured = _mapping(self.audit.get("quality"))
        if not _mapping(_mapping(quality.get("profile")).get("decoded")) and measured:
            quality = {**quality, **measured}
        self.quality = quality
        self.profile = _profile(quality.get("profile"))
        self.header = self.profile.header if self.profile is not None else aq.HeaderFacts()
        self.decoded = self.profile.decoded if self.profile is not None else None
        self.made_from = _mapping(self.fact("made_from"))
        self.lossless = bool(self.fact("lossless")) and not self.made_from
        self.kept = bool(member.get("kept"))
        # 0.9.11: what the Sound workshop did to it, and the song that it is the person's own copy
        # of ("" when the ranking compared it like any other).
        self.sound = sound_text(_mapping(self.fact("sound")))
        self.own_of = str(self.fact("own_copy_of") or "")
        # The step that decided, and the copy it lost to ("" for a kept copy).
        source = member
        if self._stage(member) == "chosen" and self._stage(self.audit) not in {"", "chosen"}:
            source = self.audit
        self.stage = self._stage(source)
        self.successor = copy_key(str(source.get("successor_path") or ""))
        # A third copy that ruled this one out, where the kept one alone wouldn't have.
        self.against = copy_key(str(source.get("decided_against") or ""))
        self.album_code = str(self.fact("album_decision") or "")

    @staticmethod
    def _stage(member: _Record) -> str:
        return str(member.get("deciding_stage") or member.get("decided_by") or "")

    def fact(self, name: str) -> Any:
        value = self.member.get(name)
        return self.audit.get(name) if value is None else value

    @property
    def analysed(self) -> bool:
        return self.decoded is not None

    @property
    def suffix(self) -> str:
        return _parts(self.path)[-1].rpartition(".")[2].upper() if self.path else ""

    @property
    def format(self) -> str:
        """The format's name: the codec's when known ("AAC" in an .m4a file)."""

        codec = str(self.quality.get("codec") or self.header.codec)
        if self.made_from or codec not in aq.CODEC_LABELS or codec == "unknown":
            return self.suffix or str(self.fact("format") or "").upper()
        return aq.CODEC_LABELS[codec]

    @property
    def kbps(self) -> int:
        """The bit rate; a file made from a lossy one has that file's."""

        source = self.made_from or {"bitrate_kbps": self.fact("bitrate_kbps")}
        return round(_number(source.get("bitrate_kbps")) or 0)

    @property
    def counted_kbps(self) -> int:
        """What the ranking counted: less for an MP3 that sounds like one of a lower bit rate,
        more for a variable bit rate or a newer format."""

        real = None if self.made_from else _number(self.quality.get("equivalent_kbps"))
        return self.kbps if real is None or self.lossless else round(real)

    @property
    def cutoff_khz(self) -> float | None:
        cutoff = None if self.decoded is None else _number(self.decoded.cutoff_hz)
        return None if cutoff is None else round(cutoff / 1000, 1)

    @property
    def title(self) -> str:
        """What the copy is: "FLAC, CD quality" or "MP3, 128 kbps"."""

        words = [self.format]
        if self.made_from:
            return words[0]
        if not self.lossless:
            return ", ".join([*words, f"{display_number(self.kbps)} kbps"] if self.kbps else words)
        bits = self.header.bits_per_sample
        rate = _number(self.fact("sample_rate") or self.header.sample_rate)
        if not bits or not rate:
            return ", ".join([*words, msg.DUP_WHY_LOSSLESS()])
        if bits == 16 and rate == 44_100:
            return ", ".join([*words, msg.DUP_WHY_CD()])
        return ", ".join([*words, msg.DUP_WHY_BITS(bits=int(bits)), _khz(rate / 1000)])

    @property
    def missing_seconds(self) -> float:
        if self.decoded is None:
            return 0.0
        return aq.missing_seconds(self.decoded, _number(self.fact("duration_seconds")))

    @property
    def length(self) -> float | None:
        """The seconds that really play."""

        seconds = _number(self.fact("duration_seconds"))
        return None if seconds is None else max(0.0, seconds - self.missing_seconds)

    @property
    def transcode(self) -> _Record:
        return _mapping(self.quality.get("transcode"))


def _profile(document: object) -> aq.QualityProfile | None:
    if not isinstance(document, Mapping):
        return None
    try:
        return aq.QualityProfile.from_document(document)
    except (TypeError, ValueError):
        return None


def _khz(value: float) -> str:
    return f"{display_number(round(value, 1))} kHz"


def _clock(seconds: float) -> str:
    whole = round(seconds)
    hours, rest = divmod(whole, 3600)
    minutes, left = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{left:02d}" if hours else f"{minutes}:{left:02d}"


# -- the steps: their sentences and pictures -----------------------------------------------------

# A sentence, or what says it from the facts of the losing and the kept copy.
Words = Message | Callable[[Copy, Copy], str]
# The two values (the losing copy's, the kept copy's) as a picture; None: only the sentence.
Picture = Callable[[Copy, Copy], Evidence | None]


@dataclass(frozen=True, slots=True)
class Stage:
    """A step that can decide: its name, why a copy goes, what the kept one has, its picture."""

    label: Message
    lost: Words
    ahead: Words
    picture: Picture | None = None
    # Compared only after every step about the sound: "Same quality" stands before its sentence.
    late: bool = False


def _say(words: Words, lost: Copy, kept: Copy) -> str:
    if not isinstance(words, Message):
        return words(lost, kept)
    return words(format=kept.format) if "format" in words.fields else words()


def _bars(lost: float | None, kept: float | None, text: Callable[[float], str]) -> Evidence | None:
    """Two bars from zero on one scale, only where the kept copy really has more."""

    if lost is None or kept is None or lost < 0 or kept <= lost or text(lost) == text(kept):
        return None
    return Evidence("bars", text(lost), text(kept), lost / kept, 1.0)


def _values(lost: str, kept: str, note: str = "") -> Evidence | None:
    if not lost or not kept or lost == kept:
        return None
    return Evidence("values", lost, kept, other_note=note)


def _kbps(value: float) -> str:
    return f"{display_number(round(value))} kbps"


def _rate_words(lost: Copy, kept: Copy) -> str:
    if kept.kbps > lost.kbps > 0:
        return msg.DUP_WHY_RATE(format=kept.format)
    real = _number(lost.transcode.get("implied_kbps"))
    if lost.transcode.get("suspected") and real and lost.kbps > real and lost.analysed:
        return msg.DUP_WHY_SOUNDS_LIKE(said=lost.kbps, real=round(real))
    if not lost.kbps or not kept.kbps:
        return msg.DUP_WHY_LOWER(format=kept.format)
    if lost.kbps == kept.kbps:
        # The same format too: only the variable bit rate counts for more.
        variable = kept.format == lost.format and kept.header.bitrate_mode in {"vbr", "abr"}
        words = msg.DUP_WHY_VARIABLE if variable else msg.DUP_WHY_SAME_RATE
        return words(format=kept.format)
    return msg.DUP_WHY_LESS_RATE(format=kept.format)


def _rate_ahead(lost: Copy, kept: Copy) -> str:
    return (msg.DUP_WHY_IT_RATE if kept.kbps > lost.kbps > 0 else msg.DUP_WHY_IT_BETTER)()


def _rate_bars(lost: Copy, kept: Copy) -> Evidence | None:
    """The bit rates as they counted: "192 kbps, counts as 240" has the longer bar."""

    if not lost.kbps or not 0 < lost.counted_kbps < kept.counted_kbps:
        return None
    share = lost.counted_kbps / kept.counted_kbps
    return Evidence("bars", _rate_value(lost), _rate_value(kept), share, 1.0)


def _lossy(lost: Copy, kept: Copy) -> str:
    return (msg.DUP_WHY_TRULY if lost.made_from else msg.DUP_WHY_LOSSY)(format=kept.format)


def _lossless_ahead(lost: Copy, _kept: Copy) -> str:
    return (msg.DUP_WHY_IT_TRULY if lost.made_from else msg.DUP_WHY_IT_LOSSLESS)()


def _playback_view(copy: Copy) -> aq.CopyQuality:
    codes = copy.fact("repair_codes")
    return aq.CopyQuality(
        copy.path,
        copy.profile,
        copy.header,
        str(copy.fact("integrity")),
        _number(copy.fact("duration_seconds")),
        repair_codes=tuple(codes) if isinstance(codes, (tuple, list)) else (),
    )


def _playback_value(copy: Copy) -> str:
    return playback_words(_playback_view(copy))


def playback_words(copy: aq.CopyQuality) -> str:
    decoded = copy.decoded
    words = []
    if decoded is not None:
        if decoded.decoded_seconds == 0:
            words.append(msg.DUP_WHY_PLAY_EMPTY())
        elif (missing := aq.missing_seconds(decoded, copy.duration)) > aq.TRUNCATED_SECONDS:
            words.append(msg.DUP_WHY_PLAY_MISSING(seconds=missing))
        if decoded.md5_ok is False:
            words.append(msg.DUP_WHY_SUM_FAILED())
        if aq.playback_errors(decoded):
            words.append(msg.DUP_WHY_PLAY_ERRORS(n=decoded.decode_errors))
    state = copy.integrity
    if state == "repairable":
        codes = copy.repair_codes
        faults = []
        if TRUNCATED_FRAME_CODE in codes:
            faults.append(msg.DUP_WHY_SHORT_FRAME())
        if DURATION_HEADER_CODE in codes:
            faults.append(msg.DUP_WHY_WRONG_LENGTH())
        words.append(msg.DUP_WHY_PLAY_REPAIR(fault=", ".join(faults) or msg.DUP_WHY_SMALL_FAULT()))
    elif state in {"damaged", "fail"}:
        words.append(_DAMAGE_WORDS[state]())
    if decoded is None:
        words.append(msg.DUP_PROOF_UNMEASURED())
    return ", ".join(words) or msg.DUP_WHY_PLAY_CLEAN()


def _playback_reason(lost: Copy, kept: Copy) -> str:
    return msg.DUP_WHY_PLAY_PAIR(here=_playback_value(lost), there=_playback_value(kept))


def _album_damage(copy: Copy) -> str:
    view = _playback_view(copy)
    if not aq.damage_known(view) and view.integrity != "repairable":
        return ""
    return msg.DUP_WHY_PLAY_ALBUM(fault=playback_words(view))


def _damage(lost: Copy, kept: Copy) -> str:
    state = str(lost.fact("integrity"))
    if state == "attention":
        return msg.DUP_WHY_UNUSUAL()
    if state == "damaged" and str(kept.fact("integrity")) == "pass":
        return msg.DUP_WHY_DAMAGED_ONLY(format=kept.format)
    words = {"repairable": msg.DUP_WHY_FAULT, "fail": msg.DUP_WHY_CHECK_FAILED}
    return words.get(state, msg.DUP_WHY_DAMAGE)(format=kept.format)


def _errors(copy: Copy) -> str:
    count = 0 if copy.decoded is None else copy.decoded.decode_errors
    return msg.DUP_WHY_ERROR_COUNT(n=count) if count else msg.DUP_WHY_NONE()


def _warnings(copy: Copy) -> str:
    count = 0 if copy.decoded is None else copy.decoded.decode_warnings
    return msg.DUP_WHY_WARNING_COUNT(n=count) if count else msg.DUP_WHY_NONE()


def _trouble(lost: Copy, kept: Copy) -> Literal["", "sum", "errors", "warnings"]:
    """What the decoder found more of in the copy that goes ("": the facts don't say)."""

    if lost.decoded is None or kept.decoded is None:
        return ""
    here, there = aq.error_score(lost.decoded), aq.error_score(kept.decoded)
    if here[0] < there[0] or (
        lost.decoded.decode_errors and not kept.decoded.decode_errors and here == there
    ):
        return "sum" if lost.decoded.md5_ok is False else "errors"
    return "warnings" if here < there else ""


def _error_words(lost: Copy, kept: Copy) -> str:
    if _trouble(lost, kept) == "warnings":
        return msg.DUP_WHY_WARNINGS(format=kept.format)
    return _playback_reason(lost, kept)


def _error_values(lost: Copy, kept: Copy) -> Evidence | None:
    values = {"errors": _errors, "warnings": _warnings}.get(_trouble(lost, kept))
    return None if values is None else _values(values(lost), values(kept))


def _missing(lost: Copy, _kept: Copy) -> str:
    seconds = round(lost.missing_seconds)
    return msg.DUP_WHY_MISSING(n=seconds) if seconds else msg.DUP_WHY_INCOMPLETE()


def _cut(lost: Copy, _kept: Copy) -> str:
    decoded = lost.decoded
    if decoded is None or not (decoded.abrupt_end or decoded.abrupt_start):
        return msg.DUP_WHY_INCOMPLETE()
    return msg.DUP_WHY_CUT_END() if decoded.abrupt_end else msg.DUP_WHY_CUT_START()


def _lengths(lost: Copy, kept: Copy) -> Evidence | None:
    return _bars(lost.length, kept.length, _clock)


def _counted(name: str, words: Message) -> Picture:
    def picture(lost: Copy, kept: Copy) -> Evidence | None:
        if lost.decoded is None or kept.decoded is None:
            return None
        here, there = int(getattr(lost.decoded, name)), int(getattr(kept.decoded, name))
        if here <= there:
            return None
        return _values(words(n=here), words(n=there) if there else msg.DUP_WHY_NONE())

    return picture


def _tones(lost: Copy, kept: Copy) -> Evidence | None:
    return _bars(lost.cutoff_khz, kept.cutoff_khz, _khz)


def _depth(copy: Copy) -> tuple[int, float] | None:
    bits = aq.effective_bits(copy.header, copy.decoded)
    rate = _number(aq.effective_sample_rate(copy.header, copy.decoded))
    return None if not bits or rate is None else (bits, rate / 1000)


def _bits(value: float) -> str:
    return msg.DUP_WHY_BITS(bits=round(value))


def _detail(lost: Copy, kept: Copy) -> Evidence | None:
    here, there = _depth(lost), _depth(kept)
    if here is None or there is None:
        return None
    if here[0] == there[0]:
        return _bars(here[1], there[1], _khz)
    if here[1] == there[1]:
        return _bars(here[0], there[0], _bits)
    return _values(_detail_text(here), _detail_text(there))


def _detail_text(depth: tuple[int, float]) -> str:
    return f"{_bits(depth[0])}, {_khz(depth[1])}"


def _sample_rates(lost: Copy, kept: Copy) -> Evidence | None:
    def rate(copy: Copy) -> float | None:
        value = _number(copy.fact("sample_rate") or copy.header.sample_rate)
        return None if value is None else value / 1000

    return _bars(rate(lost), rate(kept), _khz)


def _dynamic(lost: Copy, kept: Copy) -> Evidence | None:
    def value(copy: Copy) -> float | None:
        return None if copy.decoded is None else _number(copy.decoded.dynamic_range_db)

    return _bars(value(lost), value(kept), lambda number: f"{display_number(round(number, 1))} dB")


def _folder(copy: Copy, other: Copy) -> str:
    """The copy's folder, with as many parent folders as it takes to tell the two apart."""

    mine, theirs = _parts(copy.path)[:-1], _parts(other.path)[:-1]
    for count in range(2, max(len(mine), len(theirs)) + 1):
        if mine[-count:] != theirs[-count:]:
            folders = [part for part in mine[-count:] if part not in {"\\", "/"}]
            return " / ".join(part.rstrip("\\") for part in folders)
    return ""


def _preferred(lost: Copy, kept: Copy) -> bool:
    """Whether the kept copy's folder stands in the person's folder order before every other
    one. With two named folders the record doesn't say on which side of the others they are."""

    places = [str(copy.fact("location") or OTHER_FOLDERS) for copy in (kept, lost)]
    return places[0] != OTHER_FOLDERS and places[1] == OTHER_FOLDERS


def _location(lost: Copy, kept: Copy) -> Evidence | None:
    note = msg.DUP_WHY_NOTE_PREFERRED() if _preferred(lost, kept) else ""
    return _values(_folder(lost, kept), _folder(kept, lost), note)


def _location_ahead(lost: Copy, kept: Copy) -> str:
    return (msg.DUP_WHY_IT_PREFERRED if _preferred(lost, kept) else msg.DUP_WHY_IT_FOLDER)()


_FITTING: Final = {
    "artist_album": msg.DUP_WHY_IT_ALBUM_FOLDER,
    "album": msg.DUP_WHY_IT_ALBUM_FOLDER,
    "artist": msg.DUP_WHY_IT_ARTIST_FOLDER,
}


def _fit(lost: Copy, kept: Copy) -> Evidence | None:
    note = msg.DUP_WHY_NOTE_FOLDER() if str(kept.fact("folder_fit")) in _FITTING else ""
    return _values(_folder(lost, kept), _folder(kept, lost), note)


def _fit_ahead(_lost: Copy, kept: Copy) -> str:
    return _FITTING.get(str(kept.fact("folder_fit")), msg.DUP_WHY_IT_FOLDER)()


def _named(copy: Copy) -> bool:
    return bool(copy.fact("standard_name") == 4)


def _names(lost: Copy, kept: Copy) -> Evidence | None:
    note = msg.DUP_WHY_NOTE_NAME() if _named(kept) else ""
    return _values(_parts(lost.path)[-1], _parts(kept.path)[-1], note)


def _name_ahead(_lost: Copy, kept: Copy) -> str:
    return (msg.DUP_WHY_IT_NAMED if _named(kept) else msg.DUP_WHY_IT_NAME)()


def _path_words(lost: Copy, kept: Copy) -> str:
    return (msg.DUP_WHY_BY_PATH if len(kept.path) < len(lost.path) else msg.DUP_WHY_BY_ORDER)()


def _path_ahead(lost: Copy, kept: Copy) -> str:
    return (msg.DUP_WHY_IT_PATH if len(kept.path) < len(lost.path) else msg.DUP_WHY_IT_ORDER)()


def _paths(lost: Copy, kept: Copy) -> Evidence | None:
    """The places from the folder where they part. What both share changes neither which is
    shorter nor which comes first."""

    this, other = _parts(lost.path), _parts(kept.path)
    shared = 0
    while shared < min(len(this), len(other)) - 1 and this[shared] == other[shared]:
        shared += 1
    return _values(" / ".join(this[shared:]), " / ".join(other[shared:]))


_DAMAGE = Stage(msg.DUP_WHY_STEP_DAMAGE, _damage, msg.DUP_WHY_IT_SOUND)
_REPAIR = Stage(msg.DUP_WHY_STEP_REPAIR, msg.DUP_WHY_BY_REPAIR, msg.DUP_WHY_IT_READY, late=True)
_RATE = Stage(msg.DUP_STEP_BITRATE, _rate_words, _rate_ahead, _rate_bars)
_DETAIL = Stage(msg.DUP_WHY_STEP_DETAIL, msg.DUP_WHY_DETAIL, msg.DUP_WHY_IT_DETAIL, _detail)
_ENCODER = Stage(msg.DUP_WHY_STEP_ENCODER, msg.DUP_WHY_ENCODER, msg.DUP_WHY_IT_ENCODER)
_TONES = Stage(msg.DUP_WHY_STEP_TONES, msg.DUP_WHY_TONES, msg.DUP_WHY_IT_TONES, _tones)
_ORIGINAL = Stage(msg.DUP_STEP_ORIGIN, msg.DUP_WHY_ORIGINAL, msg.DUP_WHY_IT_ORIGINAL)

# Every step the ranking can name (``deciding_stage``, ``decided_by``, a round's row): a step
# without an entry fails tests/unit/test_v0910_why_kept.py.
STAGES: Final[Mapping[str, Stage]] = {
    "drm": Stage(msg.DUP_WHY_STEP_DRM, msg.DUP_WHY_DRM, msg.DUP_WHY_IT_FREE),
    "lossless": Stage(msg.DUP_WHY_STEP_LOSSLESS, _lossy, _lossless_ahead),
    "integrity": _DAMAGE,
    "integrity.playback": Stage(
        msg.DUP_WHY_STEP_DAMAGE,
        _playback_reason,
        msg.DUP_WHY_IT_SOUND,
    ),
    "integrity.verdict": _DAMAGE,
    "integrity.errors": Stage(
        msg.DUP_WHY_STEP_DAMAGE, _error_words, msg.DUP_WHY_IT_SOUND, _error_values
    ),
    "integrity.repair": _REPAIR,
    "repair": _REPAIR,
    "completeness": Stage(
        msg.DUP_WHY_STEP_MISSING, msg.DUP_WHY_INCOMPLETE, msg.DUP_WHY_IT_COMPLETE
    ),
    "completeness.truncated": Stage(
        msg.DUP_WHY_STEP_MISSING, _missing, msg.DUP_WHY_IT_COMPLETE, _lengths
    ),
    "completeness.cut": Stage(msg.DUP_WHY_STEP_MISSING, _cut, msg.DUP_WHY_IT_COMPLETE, _lengths),
    "completeness.dropouts": Stage(
        msg.DUP_WHY_STEP_MISSING,
        msg.DUP_WHY_DROPOUTS,
        msg.DUP_WHY_IT_COMPLETE,
        _counted("dropouts", msg.DUP_WHY_BREAK_COUNT),
    ),
    "completeness.gaps": Stage(
        msg.DUP_WHY_STEP_MISSING,
        msg.DUP_WHY_GAPS,
        msg.DUP_WHY_IT_COMPLETE,
        _counted("silent_gaps", msg.DUP_WHY_GAP_COUNT),
    ),
    "authenticity": _TONES,
    "authenticity.source": Stage(msg.DUP_WHY_STEP_TRULY, msg.DUP_WHY_TRULY, msg.DUP_WHY_IT_TRULY),
    "resolution": _DETAIL,
    "resolution.channels": Stage(msg.DUP_WHY_STEP_DETAIL, msg.DUP_WHY_MONO, msg.DUP_WHY_IT_STEREO),
    "resolution.depth": _DETAIL,
    "resolution.padding": Stage(
        msg.DUP_WHY_STEP_DETAIL, msg.DUP_WHY_PADDING, msg.DUP_WHY_IT_COMPACT
    ),
    "resolution.sample_rate": Stage(
        msg.DUP_WHY_STEP_DETAIL, msg.DUP_WHY_DETAIL, msg.DUP_WHY_IT_DETAIL, _sample_rates
    ),
    "bitrate": _RATE,
    "bitrate.lossy": _RATE,
    "bitrate.lossless": Stage(msg.DUP_STEP_BITRATE, msg.DUP_WHY_LOW_LOSSLESS, _rate_ahead),
    "origin": _ORIGINAL,
    "origin.original": _ORIGINAL,
    "origin.source": Stage(msg.DUP_STEP_ORIGIN, msg.DUP_WHY_FROM_KEPT, msg.DUP_WHY_IT_ORIGINAL),
    "origin.sound": Stage(msg.DUP_STEP_ORIGIN, msg.DUP_WHY_SOUND, msg.DUP_WHY_IT_OWN_SOUND),
    "encoding": _ENCODER,
    "encoding.vbr": Stage(msg.DUP_WHY_STEP_ENCODER, msg.DUP_WHY_VARIABLE, msg.DUP_WHY_IT_VARIABLE),
    "encoding.encoder": _ENCODER,
    "encoding.genuine": Stage(msg.DUP_WHY_STEP_ENCODER, msg.DUP_WHY_REMADE, msg.DUP_WHY_IT_BETTER),
    "encoding.md5": Stage(msg.DUP_WHY_STEP_ENCODER, msg.DUP_WHY_CHECKSUM, msg.DUP_WHY_IT_CHECKSUM),
    "level": Stage(msg.DUP_WHY_STEP_LOUDNESS, msg.DUP_WHY_LEVEL, msg.DUP_WHY_IT_LOUDNESS),
    "level.quiet": Stage(msg.DUP_WHY_STEP_LOUDNESS, msg.DUP_WHY_QUIET, msg.DUP_WHY_IT_LOUDNESS),
    "level.clipping": Stage(msg.DUP_WHY_STEP_LOUDNESS, msg.DUP_WHY_CLIPPED, msg.DUP_WHY_IT_SOUND),
    "level.dynamic_range": Stage(
        msg.DUP_WHY_STEP_LOUDNESS, msg.DUP_WHY_DYNAMIC, msg.DUP_WHY_IT_LOUDNESS, _dynamic
    ),
    "level.dc_offset": Stage(msg.DUP_WHY_STEP_LOUDNESS, msg.DUP_WHY_OFFSET, msg.DUP_WHY_IT_SOUND),
    "fingerprint": Stage(msg.DUP_WHY_STEP_MATCH, msg.DUP_WHY_UNLIKE, msg.DUP_WHY_IT_CLOSEST),
    "remaster": Stage(
        msg.DUP_STEP_REMASTER, msg.DUP_WHY_BY_REMASTER, msg.DUP_WHY_IT_REMASTER, late=True
    ),
    "location": Stage(
        msg.DUP_WHY_STEP_PREFERRED, msg.DUP_WHY_BY_FOLDER, _location_ahead, _location, late=True
    ),
    "folder_fit": Stage(
        msg.DUP_WHY_STEP_FOLDER, msg.DUP_WHY_BY_FOLDER, _fit_ahead, _fit, late=True
    ),
    "tags": Stage(msg.DUP_WHY_STEP_TAGS, msg.DUP_WHY_BY_TAGS, msg.DUP_WHY_IT_TAGS, late=True),
    "standard_name": Stage(
        msg.DUP_WHY_STEP_NAME, msg.DUP_WHY_BY_NAME, _name_ahead, _names, late=True
    ),
    "reach": _TONES,
    "path": Stage(msg.DUP_WHY_STEP_PATH, _path_words, _path_ahead, _paths, late=True),
    # Not a step of the sound: another rule or the person decided.
    "album": Stage(msg.DUP_WHY_ALBUM, msg.DUP_WHY_ALBUMS_FIRST, msg.DUP_WHY_IT_ALBUM),
    "chosen": Stage(msg.DUP_WHY_YOURS, msg.DUP_WHY_NOT_CHOSEN, msg.DUP_PROOF_CHOSEN_REASON),
    "own_copy": Stage(msg.DUP_PATTERN_OWN_COPIES, msg.DUP_WHY_OWN_GOES, msg.DUP_WHY_OWN_STAYS),
    "format_class": Stage(msg.DUP_WHY_STEP_KIND, msg.DUP_WHY_LOWER, msg.DUP_WHY_IT_KIND),
}

# The rounds' rows that say nothing about the sound, or say it only as a hint.
_LATE_ROWS: Final = frozenset(
    {
        "repair",
        "integrity.repair",
        "remaster",
        "location",
        "folder_fit",
        "tags",
        "standard_name",
        "reach",
        "path",
        "fingerprint",
    }
)
_MADE: Final = {
    "mp3": msg.DUP_ORIGIN_MP3,
    "mp2": msg.DUP_ORIGIN_MP2,
    "aac": msg.DUP_ORIGIN_AAC,
    "vorbis": msg.DUP_ORIGIN_VORBIS,
    "opus": msg.DUP_ORIGIN_OPUS,
    "wma": msg.DUP_ORIGIN_WMA,
    "musepack": msg.DUP_ORIGIN_MUSEPACK,
}


def ahead_sentence(stage: str) -> str:
    """What the better copy has, when only the step's name is known; "" for an unknown step."""

    found = STAGES.get(stage)
    if found is None:
        return ""
    nothing = Copy({})
    return _say(found.ahead, nothing, nothing)


# -- a group -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Row:
    id: str
    state: str
    values: tuple[str | None, ...]
    out: frozenset[str]
    # An older plan does not say which copies a step let go; this one could be worked out.
    known: bool = True
    # The plan's own name, for a step that this version does not know.
    label: str = ""


@dataclass(frozen=True, slots=True)
class _Round:
    paths: tuple[str, ...]
    kept: str
    rows: tuple[_Row, ...]

    def left_at(self, key: str) -> int | None:
        """The place of the step that let the copy go."""

        return next((at for at, row in enumerate(self.rows) if key in row.out), None)


class _Group:
    """One group of copies with everything the panel says about it."""

    def __init__(
        self,
        members: Sequence[_Record],
        audit: Sequence[_Record],
        ranking: _Record,
        *,
        kept_by: str,
        kept_path: str,
        unchecked: frozenset[str],
        held: str,
        album_rule: str,
    ) -> None:
        known = {copy_key(str(member.get("path") or "")): member for member in audit}
        self.copies = [
            Copy(member, known.get(copy_key(str(member.get("path") or "")))) for member in members
        ]
        self.by_key = {copy.key: copy for copy in self.copies}
        self.place_of = {key: place for place, key in enumerate(known)}
        self.best = copy_key(kept_path)
        self.yours = kept_by == "you"
        self.unchecked = frozenset(copy_key(path) for path in unchecked)
        self.held = held
        self.album = album_rule in {"whole_album", "album_vs_album"}
        self.rounds = [self._read(entry) for entry in _entries(ranking.get("rounds"))]
        # A copy that the person made stands apart: it was kept for no other one.
        self.kept = [copy for copy in self.copies if copy.kept and not copy.own_of]
        self.stays = [copy for copy in self.copies if copy.kept or copy.key in self.unchecked]
        self.goes = [copy for copy in self.copies if copy not in self.stays]
        # More than one kept copy: a sentence names the one it means.
        self.several = len(self.kept) > 1
        self.mixed_formats = len({copy.lossless for copy in self.copies}) > 1
        self.places = self._places()

    # What was compared --------------------------------------------------------------------------

    def _read(self, entry: _Record) -> _Round:
        paths = tuple(copy_key(str(path)) for path in entry.get("paths") or ())
        rows = []
        for step in _entries(entry.get("steps")):
            name, state = str(step.get("id") or ""), str(step.get("state") or "")
            out, known = step.get("out"), True
            if out is None and state == "decides":
                # A plan saved before 0.9.10: the copies' own deciding steps tell most of it.
                out = [
                    path
                    for path in paths
                    if (copy := self.by_key.get(path)) is not None
                    and not copy.kept
                    and copy.stage
                    and name in {copy.stage, aq.factor_of(copy.stage)}
                ]
                known = bool(out)
            values = tuple(
                None if value is None else str(value) for value in step.get("values") or ()
            )
            gone = frozenset(copy_key(str(path)) for path in out or ())
            rows.append(_Row(name, state, values, gone, known, str(step.get("label") or name)))
        kept = copy_key(str(entry.get("kept") or ""))
        self._last_out(rows, paths, kept)
        return _Round(paths, kept, tuple(self._source_step(rows, paths)))

    def _last_out(self, rows: list[_Row], paths: Sequence[str], kept: str) -> None:
        """An older plan: the last step that decided let go of everyone but the best copy."""

        at = max((n for n, row in enumerate(rows) if row.state == "decides"), default=None)
        if at is None or kept not in paths or not all(row.known for row in rows[:at]):
            return
        if self.yours and kept == self.best:
            return  # The person's copy: the record does not name the one the steps preferred.
        before = frozenset[str]().union(*(row.out for row in rows[:at]))
        if not rows[at].known:
            rows[at] = replace(rows[at], out=frozenset(paths) - before - {kept}, known=True)

    def _source_step(self, rows: list[_Row], paths: Sequence[str]) -> list[_Row]:
        """A copy made from a lossy file leaves right after the lossless step. The plan lists it
        with the high tones, which are compared later: the two become two rows again."""

        at = next((n for n, row in enumerate(rows) if row.id == "authenticity"), None)
        if at is None:
            return rows
        tones = rows[at]
        left = len(set(paths).difference(*(row.out for row in rows[:at])))
        if tones.state == "tie" and left < 2 and all(row.known for row in rows[:at]):
            # Only the origin was compared, at the start: one copy was left for the high tones.
            rows[at] = replace(tones, state="not_needed")
            return rows
        made = frozenset(
            key for key in tones.out if key in self.by_key and self.by_key[key].made_from
        )
        if not made:
            return rows
        rest = tones.out - made
        gone = made.union(*(row.out for row in rows[:at]))
        state = tones.state if rest else "tie" if len(paths) - len(gone) > 1 else "not_needed"
        rows[at] = replace(tones, state=state, out=rest)
        first = [n + 1 for n, row in enumerate(rows[:2]) if row.id in {"lossless", "drm"}]
        place = max(first, default=0)
        rows.insert(place, _Row("authenticity.source", "decides", tones.values, made, tones.known))
        return rows

    def _round_of(self, *copies: Copy) -> _Round | None:
        return next(
            (found for found in self.rounds if all(copy.key in found.paths for copy in copies)),
            None,
        )

    def _pick(self, chosen: Copy) -> Copy | None:
        """The copy BeatNeat would have kept instead of the one the person chose."""

        found = self._round_of(chosen)
        if found is not None and any(row.out for row in found.rows):
            left = [key for key in found.paths if found.left_at(key) is None]
            if len(left) == 1:
                return self.by_key.get(left[0])
        before = copy_key(str(chosen.audit.get("successor_path") or ""))
        if not before and found is not None and found.kept != chosen.key:
            before = found.kept
        return self.by_key.get(before)

    def _stage_between(self, lost: Copy, kept: Copy) -> str:
        """The step at which ``lost`` left for ``kept``; "" when the record does not say."""

        if lost.successor == kept.key and lost.stage in STAGES:
            return lost.stage
        found = self._round_of(lost, kept)
        at = None if found is None else found.left_at(lost.key)
        return "" if found is None or at is None else found.rows[at].id

    def _better_sound(self, first: Copy, second: Copy) -> bool:
        """Whether ``first`` beat ``second`` at a step about the sound."""

        found = self._round_of(first, second)
        at = None if found is None else found.left_at(second.key)
        if found is None or at is None or found.rows[at].id in _LATE_ROWS:
            return False
        other = found.left_at(first.key)
        return other is None or other > at

    # Words ----------------------------------------------------------------------------------------

    def _places(self) -> dict[str, str]:
        shown = [_shown(copy.path) for copy in self.copies]
        return {
            copy.key: place if shown.count(place) == 1 else copy.path
            for copy, place in zip(self.copies, shown, strict=True)
        }

    def _keeper(self, lost: Copy) -> Copy | None:
        """The kept copy a removed one loses to, or None when the record does not name it."""

        found = self.by_key.get(lost.successor)
        if found is not None and found.key != lost.key and found in self.stays:
            return found
        alike = [copy for copy in self.kept if copy.lossless == lost.lossless]
        return alike[0] if len(alike) == 1 else None

    def _same_quality(self, lost: Copy, kept: Copy) -> str:
        """What stands before a step that came after every step about the sound. "Same quality"
        only when each of them was compared and none told the copies apart."""

        found = self._round_of(lost, kept)
        detailed = bool(lost.quality) and bool(kept.quality)
        if found is None:
            if not detailed:
                return ""
            complete = lost.analysed and kept.analysed
        else:
            sound = [row for row in found.rows if row.id not in _LATE_ROWS]
            complete = all(row.state in {"tie", "decides"} for row in sound)
        if not complete:
            return msg.DUP_WHY_NOT_KNOWN()
        early = found is not None and any(
            {lost.key, kept.key} & row.out for row in found.rows if row.id not in _LATE_ROWS
        )
        about = early or lost.kbps != kept.kbps or lost.format != kept.format
        if lost.lossless and kept.lossless:
            about = early or _depth(lost) != _depth(kept)
        if self.several:
            return (msg.DUP_WHY_ABOUT_AS if about else msg.DUP_WHY_SAME_AS)(format=kept.format)
        return (msg.DUP_WHY_ABOUT if about else msg.DUP_WHY_SAME)()

    def _made(self, copy: Copy) -> str:
        sound = f"{_capital(copy.sound)}." if copy.sound else ""
        if not copy.made_from:
            return sound
        source = _MADE.get(str(copy.made_from.get("codec")), msg.DUP_ORIGIN_LOSSY)
        return _join(sound, msg.DUP_WHY_MADE(source=source()))

    def _by_a_third(self, lost: Copy, stage: str) -> str:
        """Why ``lost`` went out, where neither it nor the kept copy had the better value."""

        third, step = self.by_key.get(lost.against), STAGES.get(stage)
        if third is None or step is None or step.late:
            return ""
        if aq.factor_of(stage) == "bitrate" and third.kbps > lost.kbps > 0:
            return msg.DUP_WHY_RATE_FAR(rate=third.kbps)
        return msg.DUP_WHY_OTHER_BETTER(step=step.label())

    def _order(self, lost: Copy, kept: Copy, stage: str) -> str:
        """The order of the settings, where the other order would have kept ``lost``."""

        if stage in {"integrity.playback", "integrity.errors"}:
            return ""
        factor = aq.factor_of(stage)
        if factor in {"integrity", "completeness"} and not (lost.lossless or kept.lossless):
            more = lost.counted_kbps > kept.counted_kbps > 0
            return msg.DUP_WHY_FAULTS_FIRST() if more else ""
        found = self._round_of(lost, kept)
        if factor != "bitrate" or found is None:
            return ""
        steps = [row.id for row in found.rows]
        early = "integrity" in steps and steps.index("bitrate") < steps.index("integrity")
        better = _FAULTS.get(str(lost.fact("integrity")), 0) < _FAULTS.get(
            str(kept.fact("integrity")), 0
        )
        return msg.DUP_WHY_RATE_FIRST() if early and better else ""

    def _lost(self, lost: Copy, kept: Copy | None, stage: str) -> str:
        """Why ``lost`` goes, in one or two short sentences."""

        step = STAGES.get(stage)
        if step is None:
            return ""
        if other := self._by_a_third(lost, stage):
            return other
        if step.late:
            if kept is not None:
                return _join(self._same_quality(lost, kept), _say(step.lost, lost, kept))
            return step.lost() if isinstance(step.lost, Message) else ""
        if kept is None:
            plain = isinstance(step.lost, Message) and not step.lost.fields
            return _say(step.lost, lost, lost) if plain else ""
        return _join(_say(step.lost, lost, kept), self._order(lost, kept, stage))

    def _removed(self, copy: Copy) -> tuple[str, Evidence | None]:
        """A removed copy's reason and picture."""

        kept = self._keeper(copy)
        made = self._made(copy)
        if copy.own_of:
            return _join(made, msg.DUP_WHY_OWN_GOES()), None
        chosen = self.by_key.get(self.best) if self.yours else None
        # It goes for the person's copy, unless a kept copy of its own kind stays beside that one.
        own = any(other.lossless == copy.lossless for other in self.kept)
        if chosen is not None and (chosen.lossless == copy.lossless or not own) and not self.held:
            pick = self._pick(chosen)
            if pick is not None and pick.key != chosen.key:
                if pick.key != copy.key:
                    return _join(made, msg.DUP_WHY_NOT_CHOSEN()), None
                stage = self._stage_between(chosen, copy)
                if (step := STAGES.get(stage)) is None:
                    return _join(made, msg.DUP_WHY_WOULD_KEEP()), None
                return (
                    _join(made, msg.DUP_WHY_WOULD_KEEP(), _say(step.ahead, chosen, copy)),
                    _turned(step.picture(chosen, copy) if step.picture else None),
                )
            if copy.stage == "chosen" and (pick is None or copy.stage not in STAGES):
                return _join(made, msg.DUP_WHY_NOT_CHOSEN()), None
        if copy.album_code == "album_removed_whole":
            return _join(made, msg.DUP_WHY_ALBUM_GOES(), _album_damage(copy)), None
        if copy.stage == "album":
            if copy.album_code == "loose_removed":
                better = kept is not None and self._better_sound(copy, kept)
                words = (msg.DUP_WHY_SINGLE_BETTER if better else msg.DUP_WHY_SINGLE)()
            elif copy.album_code == "album_copy_removed":
                words = msg.DUP_WHY_ALBUM_SECOND()
            else:
                words = msg.DUP_WHY_ALBUMS_FIRST()
            return _join(made, words), None
        stage = copy.stage
        if stage in {"", "chosen"} and kept is not None:
            stage = self._stage_between(copy, kept) or stage
        step = STAGES.get(stage)
        picture = None
        if step is not None and step.picture is not None and kept is not None:
            picture = None if self._by_a_third(copy, stage) else step.picture(copy, kept)
        words = self._lost(copy, kept, stage)
        if not words and self.yours:
            words = msg.DUP_WHY_NOT_CHOSEN()
        return _join(made, words), picture

    def _kept(self, copy: Copy) -> tuple[str, str, Icon]:
        """A kept copy's badge, reason and picture sign."""

        made = self._made(copy)
        repair = msg.DUP_WHY_REPAIR() if copy.fact("repair_planned") and self.goes else ""
        if copy.own_of and copy.key != self.best:
            badge = msg.DUP_PROOF_OWN_COPY(name=_parts(copy.own_of)[-1])
            return badge, _join(made, msg.DUP_WHY_OWN_STAYS()), "yours"
        if self.held:
            badge = msg.DUP_LISTEN_BADGE() if self.mixed_formats else msg.DUP_WHY_BEST()
            if copy.key != self.best or self.yours:
                badge = ""
            if copy.key == self.best and self.yours:
                return msg.DUP_WHY_YOURS(), _join(msg.DUP_PROOF_CHOSEN_REASON(), made), "yours"
            return badge, made, "keep"
        if self.yours and copy.key == self.best:
            return (
                msg.DUP_WHY_YOURS(),
                _join(msg.DUP_PROOF_CHOSEN_REASON(), made, repair),
                "yours",
            )
        if copy.key in self.unchecked:
            return msg.DUP_WHY_YOURS(), _join(msg.DUP_WHY_STAYS(), made), "yours"
        if self.album and copy.album_code == "album_kept":
            unit = _mapping(copy.fact("album_unit"))
            songs = _number(unit.get("files") or unit.get("track_count"))
            words = msg.DUP_WHY_IN_ALBUM(n=int(songs)) if songs else msg.DUP_WHY_IN_ALBUM_PLAIN()
            return msg.DUP_WHY_ALBUM(), _join(words, made, _album_damage(copy), repair), "album"
        if self.mixed_formats:
            badge = msg.DUP_LISTEN_BADGE()
        elif copy.key == self.best:
            badge = msg.DUP_WHY_BEST()
        elif copy.made_from:
            badge = msg.DUP_WHY_BEST_LOSSY()
        else:
            badge = msg.DUP_WHY_BEST_FORMAT(format=copy.format)
        return badge, _join(made, self._kept_reason(copy), repair), "keep"

    def _kept_reason(self, copy: Copy) -> str:
        if copy.album_code in {"loose_kept_too", "class_copy_kept"}:
            on_album = next(
                (
                    other
                    for other in self.kept
                    if other.album_code == "album_kept" and other.lossless == copy.lossless
                ),
                None,
            )
            return msg.DUP_WHY_BOTH(format=on_album.format) if on_album is not None else ""
        alike = [
            other
            for other in self.copies
            if other is not copy and other.lossless == copy.lossless and not other.own_of
        ]
        if not alike and self.several:
            if copy.lossless:
                return msg.DUP_WHY_ONLY_LOSSLESS()
            return "" if copy.made_from else msg.DUP_WHY_ONLY(format=copy.format)
        losers = [other for other in self.goes if self._keeper(other) is copy]
        if not losers or any(other.key in self.unchecked for other in alike):
            return ""
        if any(other.against for other in losers):
            return ""  # A third copy was better there: that says nothing of this one.
        stages = [other.stage for other in losers]
        step = STAGES.get(stages[0])
        if step is None or stages[0] in {"album", "chosen"}:
            return ""
        if any(aq.factor_of(stage) != aq.factor_of(stages[0]) for stage in stages):
            return ""
        if len(losers) == 1 and stages[0] in {"integrity.errors", "integrity.playback"}:
            other = losers[0]
            if _trouble(other, copy) != "warnings":
                return msg.DUP_WHY_PLAY_WIN(
                    here=_playback_value(copy), there=_playback_value(other)
                )
        said = {_say(step.ahead, other, copy) for other in losers}
        return said.pop() if len(said) == 1 else ""

    # The panel ------------------------------------------------------------------------------------

    def view(self) -> WhyView:
        stays = list(self.copies) if self.held else self.stays
        goes = [] if self.held else self.goes
        # Leave extra keeps in their original positions among the proposed removals: a plan can
        # name them last.
        if self.unchecked:
            stays = [copy for copy in stays if copy.key not in self.unchecked]
            goes = sorted(
                (copy for copy in self.copies if copy in goes or copy.key in self.unchecked),
                key=lambda copy: self.place_of.get(copy.key, len(self.place_of)),
            )
        stays.sort(key=lambda copy: (copy.key != self.best, not copy.kept))
        kept = []
        for copy in stays:
            badge, reason, icon = self._kept(copy)
            kept.append(self._copy(copy, icon, badge, reason, None))
        removed = []
        for copy in goes:
            if copy.key in self.unchecked:
                removed.append(self._copy(copy, "yours", "", ticks.DUP_TICK_STAYS(), None))
                continue
            reason, evidence = self._removed(copy)
            removed.append(self._copy(copy, "remove", "", reason, evidence))
        count = len(kept)
        rounds, captions = self._steps()
        note = ""
        if rounds and self.yours:
            note = msg.DUP_WHY_STEPS_CHOSEN()
        elif rounds and self.album:
            note = msg.DUP_WHY_STEPS_ALBUM()
        return WhyView(
            title=msg.DUP_WHY_TITLE_MANY(n=count) if count > 1 else msg.DUP_CARD_WHY(),
            lead=self._lead(removed),
            kept=tuple(kept),
            removed=tuple(removed),
            rounds=rounds,
            steps_note=note,
            captions=captions,
            reasons={
                **{copy_key(copy.path): copy.reason for copy in (*kept, *removed)},
                # Clearing a tick changes the plan, not the ranking in the comparison.
                **{
                    copy.key: self._removed(copy)[0]
                    for copy in goes
                    if copy.key in self.unchecked and copy.stage in STAGES and not self.album
                },
            },
        )

    def _lead(self, removed: Sequence[WhyCopy]) -> str:
        if self.held:
            return self.held
        if self.album and any(copy.album_code == "album_kept" for copy in self.kept):
            told = {msg.DUP_WHY_SINGLE(), msg.DUP_WHY_SINGLE_BETTER(), msg.DUP_WHY_ALBUMS_FIRST()}
            if any(any(words in copy.reason for words in told) for copy in removed):
                return ""
            return msg.DUP_WHY_LEAD_ALBUMS()
        if len({copy.lossless for copy in self.kept if copy.key not in self.unchecked}) > 1:
            return msg.DUP_WHY_LEAD_FORMATS()
        return ""

    def _copy(
        self, copy: Copy, icon: Icon, badge: str, reason: str, evidence: Evidence | None
    ) -> WhyCopy:
        group = msg.DUP_CARD_DROP() if icon == "remove" else msg.DUP_WHY_KEEP()
        place = self.places[copy.key]
        said = [msg.DUP_WHY_COPY_NAME(group=group, title=copy.title), badge, place, reason]
        if evidence is not None:
            said += [
                _spoken(msg.DUP_WHY_THIS(), evidence.this, evidence.this_note),
                _spoken(msg.DUP_WHY_OTHER(), evidence.other, evidence.other_note),
            ]
        spoken = " ".join(words if words[-1] in ".!?" else f"{words}." for words in said if words)
        return WhyCopy(copy.path, icon, copy.title, place, badge, reason, evidence, spoken)

    # Every step -----------------------------------------------------------------------------------

    def _steps(self) -> tuple[tuple[WhyRound, ...], tuple[str, ...]]:
        rounds, alone = [], []
        for found in self.rounds:
            copies = [copy for key in found.paths if (copy := self.by_key.get(key)) is not None]
            if len(copies) != len(found.paths) or not found.rows:
                continue
            if self.unchecked & set(found.paths):
                continue  # Without that copy the choice is another one: these steps are old.
            if len(copies) == 1:
                alone.append(copies[0])
            else:
                rounds.append(self._round(found, copies))
        captions = []
        for copy in alone if rounds else ():
            mates = [other for other in self.copies if other.lossless == copy.lossless]
            if len(mates) == 1:
                words = msg.DUP_WHY_ALONE_LOSSLESS if copy.lossless else msg.DUP_WHY_ALONE_LOSSY
                captions.append(words(format=copy.format))
        return tuple(rounds), tuple(captions)

    def _round(self, found: _Round, copies: Sequence[Copy]) -> WhyRound:
        at = {copy.key: number for number, copy in enumerate(copies)}
        formats = {copy.format for copy in copies}
        heading = (
            msg.DUP_WHY_COMPARED(n=len(copies), format=formats.pop())
            if len(formats) == 1
            else msg.DUP_WHY_COMPARED_MIXED(n=len(copies))
        )
        last = max((n for n, row in enumerate(found.rows) if row.state == "decides"), default=-1)
        left: set[str] = set()
        steps = []
        for number, row in enumerate(found.rows):
            if row.id == "authenticity" and row.state != "decides" and not copies[0].lossless:
                continue  # Only lossless copies are compared by their high tones.
            stage = STAGES.get(row.id)
            label = stage.label() if stage is not None else row.label
            if row.id == "remaster" and number < last and row.state == "not_needed":
                # No copy says it is a remaster: nothing told them apart.
                row = replace(row, state="tie")
            if row.state == "not_needed":
                words = msg.DUP_RANK_NOT_NEEDED if number > last else msg.DUP_PROOF_UNMEASURED
                steps.append(WhyStep(label, words(), state="open"))
                continue
            found_values = self._row_values(row, copies, left)
            here = [copy.key not in left for copy in copies]
            measured = [bool(value) for value in found_values]
            values = tuple(
                msg.DUP_PROOF_UNMEASURED() if compared and not value else value
                for compared, value in zip(here, found_values, strict=True)
            )
            if row.id == "path" and row.out:
                label, values = _path_row(label, values, row, copies, left)
            if row.state != "decides":
                if not any(measured):
                    steps.append(WhyStep(label, msg.DUP_PROOF_UNMEASURED(), state="open"))
                    continue
                alike = len({value for value in values if value}) < 2 or row.id == "lossless"
                words = msg.DUP_WHY_ALIKE if alike else msg.DUP_WHY_ABOUT_ALIKE
                if measured != here:
                    words = msg.DUP_WHY_NOTHING_FOUND
                steps.append(WhyStep(label, words(), values))
                continue
            left |= row.out
            if not row.known:
                result = msg.DUP_WHY_DIFFERS()
            elif number == last and len(left) >= len(copies) - 1:
                result = msg.DUP_CARD_DECIDES()
            else:
                result = msg.DUP_WHY_LEFT(n=len(row.out))
            gone = frozenset(at[key] for key in row.out if key in at)
            steps.append(WhyStep(label, result, values, gone, "out"))
        pick = [copy for copy in copies if copy.key not in left]
        marks = []
        for copy in copies:
            if self.held:
                marks.append("")
            elif copy in self.stays:
                marks.append(msg.DUP_WHY_OTHER())
            elif self.yours and len(pick) == 1 and copy is pick[0]:
                marks.append(msg.DUP_WHY_PICK())
            else:
                marks.append(msg.DUP_CARD_DROP())
        kept = next((n for n, copy in enumerate(copies) if copy.key == found.kept), 0)
        return WhyRound(
            heading,
            _short_names(copies),
            tuple(copy.path for copy in copies),
            tuple(marks),
            kept,
            tuple(steps),
        )

    def _row_values(self, row: _Row, copies: Sequence[Copy], left: set[str]) -> tuple[str, ...]:
        """Each copy's value at a step; "" when it is not known, or the copy had left."""

        read = _ROW_VALUES.get(row.id)
        if row.id == "integrity" and any(
            copy.stage in {"integrity.playback", "integrity.errors"} for copy in copies
        ):
            read = _playback_value
        here = [number for number, copy in enumerate(copies) if copy.key not in left]

        def alike(values: Sequence[str]) -> bool:
            out = {values[number] for number in here if copies[number].key in row.out}
            return not out.isdisjoint(
                values[number] for number in here if copies[number].key not in row.out
            )

        values = [read(copy) if read is not None else "" for copy in copies]
        if row.id == "lossless" and any(
            copy.lossless and copy.key not in left | row.out for copy in copies
        ):
            # Beside a real lossless copy, one made from an MP3 file leaves at its own step.
            values = [
                msg.DUP_RANK_YES() if copy.made_from and copy.key not in row.out else value
                for copy, value in zip(copies, values, strict=True)
            ]
        more = _MORE_WORDS.get(row.id)
        # A small fault beside sound copies: only one that counts as repaired gets past the step.
        checks = {str(copies[number].fact("integrity")) for number in here}
        spared = row.id == "integrity" and not row.out and len(checks) > 1
        if more is not None and (spared or alike(values)):
            values = [more(copy, copy.key in row.out) for copy in copies]
        # Where a fact is missing, or the facts cannot show what told the copies apart, the
        # plan's own words stand here. It calls a file that nobody measured "real lossless
        # audio": that is no value of a copy.
        saved = {
            copy.key: step_value({"id": row.id}, value) if value else ""
            for copy, value in zip(copies, row.values, strict=False)
            if row.id != "authenticity"
        }
        if alike(values) and not alike([saved.get(copy.key, "") for copy in copies]):
            values = ["" for _copy in copies]
        return tuple(
            "" if copy.key in left else value or saved.get(copy.key, "")
            for copy, value in zip(copies, values, strict=True)
        )


def _path_row(
    label: str, values: tuple[str, ...], row: _Row, copies: Sequence[Copy], left: set[str]
) -> tuple[str, tuple[str, ...]]:
    """Paths of the same length are compared from A to Z: those copies show their places."""

    ahead = {len(copy.path) for copy in copies if copy.key not in left | row.out}
    goes = {len(copy.path) for copy in copies if copy.key in row.out}
    if not ahead & goes:
        return label, values
    if ahead == goes:
        label = msg.DUP_WHY_STEP_ORDER()
    return label, tuple(
        _shown(copy.path, 1) if value and (ahead == goes or len(copy.path) in ahead) else value
        for copy, value in zip(copies, values, strict=True)
    )


def _join(*sentences: str) -> str:
    return " ".join(sentence for sentence in sentences if sentence)


def _capital(words: str) -> str:
    return words[:1].upper() + words[1:]


def _spoken(who: str, value: str, note: str) -> str:
    return f"{who}: {value}, {note}" if note else f"{who}: {value}"


def _turned(evidence: Evidence | None) -> Evidence | None:
    """The same picture for the better copy, when that one goes."""

    if evidence is None:
        return None
    return Evidence(
        evidence.kind,
        evidence.other,
        evidence.this,
        evidence.other_share,
        evidence.this_share,
        evidence.other_note,
        evidence.this_note,
    )


def _short_names(copies: Sequence[Copy]) -> tuple[str, ...]:
    """The copies' file names; where two are the same, with their ending or their folders."""

    names: list[list[str]] = []
    for copy in copies:
        *folders, file = _parts(copy.path)
        stem = file.rpartition(".")[0] or file
        shown = [stem, file]
        shown += [" / ".join([*folders[-count:], stem]) for count in range(1, len(folders))]
        names.append([*shown, copy.path])
    chosen = []
    for own in names:
        others = [other for other in names if other is not own]
        chosen.append(
            next(
                (
                    name
                    for at, name in enumerate(own)
                    if all(name != other[min(at, len(other) - 1)] for other in others)
                ),
                own[-1],
            )
        )
    return tuple(chosen)


# -- the values in the steps -----------------------------------------------------------------------


def _yes(value: object) -> str:
    return (msg.DUP_RANK_YES if value else msg.DUP_RANK_NO)()


def _damage_value(copy: Copy) -> str:
    state, decoded = str(copy.fact("integrity") or ""), copy.decoded
    words = [_errors(copy)] if decoded is not None and decoded.decode_errors else []
    if decoded is not None and decoded.md5_ok is False:
        words.append(msg.DUP_WHY_SUM_FAILED())
    if decoded is not None and decoded.decode_warnings > aq.NONCONFORMANT_CLASSES[0]:
        words.append(_warnings(copy))
    if (found := _DAMAGE_WORDS.get(state)) is not None:
        words.insert(0, found())
    if words:
        return ", ".join(words)
    if state == "pass" or copy.decoded is not None:
        return msg.DUP_WHY_NONE()
    return msg.DUP_WHY_UNCHECKED() if state else ""


# How bad the damage check found a copy, as the ranking orders it (0: nothing known).
_FAULTS: Final[Mapping[str, int]] = {"attention": 1, "repairable": 2, "fail": 3, "damaged": 4}
_DAMAGE_WORDS: Final[Mapping[str, Message]] = {
    "damaged": msg.DUP_WHY_DAMAGED,
    "fail": msg.DUP_WHY_FAILED,
    "repairable": msg.DUP_WHY_SMALL_FAULT,
    "attention": msg.DUP_WHY_ODD,
}


def _damage_words(copy: Copy, goes: bool) -> str:
    """A fault that BeatNeat can repair doesn't count against a clearly better copy."""

    if str(copy.fact("integrity")) == "repairable" and not goes:
        return msg.DUP_WHY_AS_REPAIRED()
    return _damage_value(copy)


def _missing_value(copy: Copy) -> str:
    decoded = copy.decoded
    if decoded is None:
        return ""
    words = []
    if copy.missing_seconds > aq.TRUNCATED_SECONDS:
        words.append(msg.DUP_WHY_SECOND_COUNT(n=round(copy.missing_seconds)))
    if decoded.dropouts:
        words.append(msg.DUP_WHY_BREAK_COUNT(n=decoded.dropouts))
    if decoded.silent_gaps:
        words.append(msg.DUP_WHY_GAP_COUNT(n=decoded.silent_gaps))
    return ", ".join(words) or msg.DUP_WHY_NONE()


def _missing_words(copy: Copy, goes: bool) -> str:
    """An abrupt end counts only in a copy that is also shorter: the one that goes."""

    decoded = copy.decoded
    if not goes or decoded is None or not (decoded.abrupt_end or decoded.abrupt_start):
        return _missing_value(copy)
    return (msg.DUP_WHY_END if decoded.abrupt_end else msg.DUP_WHY_START)()


def _tones_value(copy: Copy) -> str:
    cutoff = copy.cutoff_khz
    return "" if cutoff is None else _khz(cutoff)


def _detail_value(copy: Copy) -> str:
    depth = _depth(copy) if copy.lossless else None
    rate = _number(copy.fact("sample_rate") or copy.header.sample_rate)
    if depth is not None:
        text = _detail_text(depth)
        bits = copy.header.bits_per_sample
        stored = _detail_text((int(bits), rate / 1000)) if bits and rate else text
        if stored != text:
            text = msg.DUP_WHY_INSIDE(sound=text, file=stored)
    elif rate is not None:
        text = _khz(rate / 1000)
    else:
        return ""
    mono = aq.effective_channels(copy.header, copy.decoded) == 1
    return f"{text}, {msg.DUP_WHY_IN_MONO()}" if mono else text


def _rate_value(copy: Copy) -> str:
    if not copy.kbps:
        return ""
    if copy.counted_kbps == copy.kbps:
        return _kbps(copy.kbps)
    return msg.DUP_WHY_COUNTS_AS(rate=copy.kbps, real=copy.counted_kbps)


def _origin_value(copy: Copy) -> str:
    if not copy.made_from:
        return _capital(copy.sound) or msg.DUP_RANK_YES()
    source = _MADE.get(str(copy.made_from.get("codec")), msg.DUP_ORIGIN_LOSSY)
    return _capital(msg.DUP_ORIGIN_MADE(source=source()))


def _sound_value(copy: Copy) -> str:
    return _capital(copy.sound) or msg.DUP_RANK_YES()


def _encoder_value(copy: Copy) -> str:
    header = copy.header
    words = [(header.bitrate_mode or "").upper(), header.encoder, header.encoder_settings]
    return " ".join(word for word in words if word) or msg.DUP_WHY_UNKNOWN()


def _encoder_words(copy: Copy, goes: bool) -> str:
    words = [_encoder_value(copy)]
    if goes and copy.kbps and (real := _number(copy.transcode.get("implied_kbps"))):
        words.append(msg.DUP_WHY_LIKE_RATE(real=round(real)))
    if goes and copy.header.md5_present is False:
        words.append(msg.DUP_WHY_NO_CHECKSUM())
    return ", ".join(words)


def _loudness_words(copy: Copy, _goes: bool) -> str:
    words, decoded = [_loudness_value(copy)], copy.decoded
    if decoded is not None and decoded.clipped_runs:
        words.append(msg.DUP_WHY_DISTORTED(n=round(decoded.clipped_runs_per_minute)))
    if decoded is not None and (decoded.dc_offset or 0) > aq.DC_OFFSET_LIMIT:
        offset = display_number(round(decoded.dc_offset or 0, 3))
        words.append(msg.DUP_WHY_DC_OFFSET(value=offset))
    return ", ".join(word for word in words if word)


def _loudness_value(copy: Copy) -> str:
    decoded = copy.decoded
    if decoded is None:
        return ""
    words = []
    if decoded.loudness_lufs is not None:
        words.append(f"{display_number(decoded.loudness_lufs, decimals=1)} LUFS")
    if decoded.dynamic_range_db is not None:
        words.append(f"DR {display_number(decoded.dynamic_range_db, decimals=1)}")
    return ", ".join(words)


def _match_value(copy: Copy) -> str:
    wrong = copy.quality.get("fingerprint_bit_error_rate")
    if isinstance(wrong, bool) or not isinstance(wrong, int | float):
        return ""
    return f"{display_number(round(100 * (1 - wrong)))} %"


def _folder_value(copy: Copy) -> str:
    place = str(copy.fact("location") or "")
    if not place:
        return ""
    return msg.DUP_RANK_NO() if place == OTHER_FOLDERS else (_parts(place) or (place,))[-1]


_FIT_VALUES: Final[Mapping[str, Message]] = {
    "artist_album": msg.DUP_RANK_YES,
    "album": msg.DUP_WHY_ON_ALBUM,
    "artist": msg.DUP_WHY_ON_ARTIST,
    "neutral": msg.DUP_RANK_NO,
    "scrambled_ipod_folder": msg.DUP_WHY_IPOD,
    "other_album": msg.DUP_WHY_ELSEWHERE,
    "sync_backup_folder": msg.DUP_WHY_BACKUP,
}
_NAME_VALUES: Final[Mapping[int, Message]] = {
    4: msg.DUP_WHY_STANDARD,
    3: msg.DUP_WHY_NEAR_STANDARD,
    2: msg.DUP_WHY_NOT_STANDARD,
    1: msg.DUP_WHY_SPECIAL_SIGNS,
    0: msg.DUP_WHY_COPY_MARK,
}


def _fit_value(copy: Copy) -> str:
    words = _FIT_VALUES.get(str(copy.fact("folder_fit") or ""))
    return words() if words is not None else ""


def _tags_value(copy: Copy) -> str:
    state = str(copy.fact("tag_status") or "")
    if not state:
        return ""
    return (msg.DUP_RANK_UNVERIFIED if state == "none" else msg.DUP_RANK_VERIFIED)()


def _name_value(copy: Copy) -> str:
    rank = copy.fact("standard_name")
    words = _NAME_VALUES.get(rank) if type(rank) is int else None
    return words() if words is not None else ""


def _repair_value(copy: Copy) -> str:
    state = copy.fact("integrity")
    return _yes(state == "repairable") if state else ""


# How a round's row shows a copy. "remaster" has no fact of its own: the plan's Yes or No.
_ROW_VALUES: Final[Mapping[str, Callable[[Copy], str]]] = {
    "drm": lambda copy: _yes(copy.header.drm) if copy.profile is not None else "",
    "lossless": lambda copy: _origin_value(copy) if copy.made_from else _yes(copy.lossless),
    "integrity": _damage_value,
    "completeness": _missing_value,
    "authenticity": _tones_value,
    "authenticity.source": _origin_value,
    "resolution": _detail_value,
    "bitrate": _rate_value,
    "origin": _origin_value,
    "origin.sound": _sound_value,
    "encoding": _encoder_value,
    "level": _loudness_value,
    "fingerprint": _match_value,
    "integrity.repair": _repair_value,
    "repair": _repair_value,
    "location": _folder_value,
    "folder_fit": _fit_value,
    "tags": _tags_value,
    "standard_name": _name_value,
    "reach": _tones_value,
    "path": lambda copy: msg.DUP_RANK_CHARACTER(n=len(copy.path)),
}
# The same with more words, where the short ones say the same of a copy that stays and of one
# that goes (the second argument) at this step.
_MORE_WORDS: Final[Mapping[str, Callable[[Copy, bool], str]]] = {
    "integrity": _damage_words,
    "completeness": _missing_words,
    "encoding": _encoder_words,
    "level": _loudness_words,
}


# -- what the page asks for ------------------------------------------------------------------------


def why_view(
    item: _Record,
    *,
    preview_group: _Record | None = None,
    members: Sequence[_Record] | None = None,
    unchecked: frozenset[str] = frozenset(),
    held: str = "",
) -> WhyView:
    """The panel for one group. ``members``: its copies with the plan's decision when there is
    one; ``unchecked``: the copies the person keeps too; ``held``: why nothing may be removed."""

    source = preview_group or item
    ranking = _mapping(source.get("ranking")) or _mapping(item.get("ranking"))
    audit = _entries(item.get("members"))
    shown = list(members) if members is not None else _entries(source.get("members")) or audit
    return _Group(
        shown,
        audit,
        ranking,
        kept_by=str(source.get("kept_by") or item.get("kept_by") or "ranking"),
        kept_path=str(source.get("kept_path") or item.get("kept_path") or ""),
        unchecked=unchecked,
        held=held,
        album_rule=str(source.get("album_rule") or item.get("album_rule") or ""),
    ).view()


def decided_words(item: _Record) -> str:
    """What decided a group, in a word or two, for the list of groups."""

    if item.get("kept_by") == "you":
        return msg.DUP_WHY_YOURS()
    members = _entries(item.get("members"))
    names = []
    for member in members:
        if member.get("kept"):
            continue
        stage = STAGES.get(str(member.get("deciding_stage") or member.get("decided_by") or ""))
        if str(member.get("album_decision") or "") == "album_removed_whole":
            stage = STAGES["album"]
        if stage is not None and stage.label() not in names:
            names.append(stage.label())
    if not names and sum(1 for member in members if member.get("kept")) > 1:
        if any(member.get("own_copy_of") for member in members):
            return msg.DUP_PATTERN_OWN_COPIES()
        names = [
            (
                msg.DUP_WHY_ALBUM
                if member.get("deciding_stage") == "album"
                else msg.DUP_WHY_STEP_KIND
            )()
            for member in members
            if member.get("kept")
        ][-1:]
    return ", ".join(names)


__all__ = [
    "FIRST_COPIES",
    "STAGES",
    "Evidence",
    "WhyCopy",
    "WhyRound",
    "WhyStep",
    "WhyView",
    "ahead_sentence",
    "copy_key",
    "decided_words",
    "why_view",
]
