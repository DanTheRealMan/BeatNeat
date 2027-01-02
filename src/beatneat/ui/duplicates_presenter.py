"""What the Duplicates workspace shows of one group of copies, in plain words (0.8.10).

Pure functions over the documents of ``library.duplicates.audit`` (a group and its members) and
``library.duplicates.remove.preview`` (each retained copy's Plex user data and what the removed
copies give it), so the comparison can be tested without a window. Nothing here reads a file or
the database: the cover sizes come from the workspace's background read.

The words follow the design spec: sentence case, no internal codes (a setting key in the ranking's
sentence is left out), "Keep · best copy" for the ranked copy, "Keep · your choice" for a copy the
user chose (``keep`` of the removal), "Remove this copy" for every other copy.
"""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from math import isfinite
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Final

from beatneat.domain.duplicate_copies import compilation_reasons
from beatneat.messages import Message, display_number, load_catalog, using_catalog, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.duplicate_ranking_text import origin_text, sound_text
from beatneat.ui.duplicate_why import WhyView, ahead_sentence, copy_key, decided_words, why_view
from beatneat.ui.storage_sizes import storage_size

KEEP_RANKED: Final = "Keep · best copy"
KEEP_CHOSEN: Final = "Keep · your choice"
KEEP_ALSO: Final = "Keep · also kept"
REMOVE: Final = "Remove this copy"
TRASH_LABEL: Final = "Recycle Bin" if sys.platform == "win32" else "Trash"
REMOVAL_DESTINATION_LABELS: Final[Mapping[str, str]] = {
    "windows_recycle_bin": TRASH_LABEL,
    "managed_recovery": "Recovery folder",
}
_PROOF_WORDS: Final[Mapping[str, Message]] = {
    "identical_file": msg.DUP_PROOF_SAME_FILE,
    "identical_audio": msg.DUP_PROOF_SAME_AUDIO,
    "same_fingerprint": msg.DUP_PROOF_SAME_PRINT,
    "matching_fingerprint": msg.DUP_PROOF_MATCHING,
    "same_recording": msg.DUP_PROOF_REVIEWED,
}
_LOSSLESS_FORMATS: Final = frozenset({"flac", "ape", "wav", "wv", "aif", "aiff"})


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, Any]]:
    return (
        [entry for entry in value if isinstance(entry, Mapping)] if isinstance(value, list) else []
    )


def combined_size(values: Iterable[object]) -> int | None:
    """An incomplete sum could understate how much space the files take."""
    total = 0
    for value in values:
        if type(value) is not int or value < 0:
            return None
        total += value
    return total


def megabytes(value: object) -> str:
    if not isinstance(value, int | float) or isinstance(value, bool) or value < 0:
        return msg.DUP_PROOF_UNMEASURED()
    return storage_size(value)


def _path_parts(path: str) -> tuple[str, ...]:
    pure = PurePosixPath(path) if path.startswith("/") else PureWindowsPath(path)
    return pure.parts


def file_name(path: str) -> str:
    parts = _path_parts(path)
    return parts[-1] if parts else path


def copy_heading(path: str) -> str:
    """The copy's place: its folder's parent and folder ("Neon Atlas / Afterglow")."""

    parts = _path_parts(path)[:-1]
    folders = [part for part in parts if part not in {"\\", "/"} and not part.endswith(":\\")]
    if not folders:
        return str(parts[0]) if parts else path
    return " / ".join(folders[-2:])


def _metric(value: float) -> str:
    return display_number(value) if viewing_draft() else f"{value:g}"


def quality_text(member: Mapping[str, Any]) -> str:
    """Format · bit rate · sample rate ("MP3 · 192 kbps · 44.1 kHz"; lossless says so)."""

    fmt = str(member.get("format") or "?").casefold()
    parts = [fmt.upper()]
    if made := _made_from(member):
        parts = [f"{fmt.upper()} {made}"]
    elif member.get("lossless") or fmt in _LOSSLESS_FORMATS:
        parts.append(msg.DUP_PROOF_LOSSLESS())
    elif member.get("bitrate_kbps"):
        measured = member["bitrate_kbps"]
        bitrate = (
            display_number(measured)
            if viewing_draft() and type(measured) in (int, float)
            else str(measured)
        )
        parts.append(f"{bitrate} kbps")
    rate = member.get("sample_rate")
    if isinstance(rate, int | float) and rate:
        parts.append(f"{_metric(rate / 1000)} kHz")
    if sound := sound_text(_mapping(member.get("sound"))):
        parts.append(sound)
    return " · ".join(parts)


def _profile(member: Mapping[str, Any]) -> Mapping[str, Any]:
    return _mapping(_mapping(member.get("quality")).get("profile"))


def _made_from(member: Mapping[str, Any]) -> str:
    """The lossy file a lossless copy was made from, in words ("" when none is known)."""

    return origin_text(str(_mapping(member.get("made_from")).get("description") or ""))


def _lossless(member: Mapping[str, Any]) -> bool:
    """Whether a copy counts as lossless: one made from a lossy file counts as that file."""

    if member.get("made_from"):
        return False
    return (
        bool(member.get("lossless")) or str(member.get("format") or "").lower() in _LOSSLESS_FORMATS
    )


def _bitrate(member: Mapping[str, Any]) -> int:
    made = _mapping(member.get("made_from"))
    rate = made.get("bitrate_kbps") if made else member.get("bitrate_kbps")
    if isinstance(rate, float) and isfinite(rate):
        rate = round(rate)
    return rate if type(rate) is int and rate > 0 else 0


def _format_line(member: Mapping[str, Any], header: Mapping[str, Any]) -> str:
    name = str(member.get("format") or msg.DUP_PROOF_UNKNOWN()).upper()
    bits = header.get("bits_per_sample")
    if made := _made_from(member):
        parts = [f"{name} {made}"]
    elif _lossless(member):
        parts = [msg.DUP_PROOF_LOSSLESS_FORMAT(name=name)]
        if type(bits) is int and bits > 0:
            parts.append(msg.DUP_PROOF_BITS(depth=bits))
    else:
        rate = _bitrate(member)
        shown = display_number(rate) if viewing_draft() else str(rate)
        parts = [f"{name} {shown} kbps" if rate else name]
    sample = member.get("sample_rate") or header.get("sample_rate")
    if isinstance(sample, int | float) and isfinite(sample) and sample > 0:
        parts.append(f"{_metric(sample / 1000)} kHz")
    if sound := sound_text(_mapping(member.get("sound"))):
        parts.append(sound)
    return " · ".join(parts)


def _encoding_facts(profile: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    header = _mapping(profile.get("header"))
    decoded = _mapping(profile.get("decoded"))
    facts = (
        (msg.DUP_PROOF_ENCODER(), header.get("encoder")),
        (
            msg.DUP_PROOF_MODE(),
            {
                "cbr": msg.DUP_PROOF_CBR(),
                "vbr": msg.DUP_PROOF_VBR(),
                "abr": msg.DUP_PROOF_ABR(),
            }.get(str(header.get("bitrate_mode") or "")),
        ),
        (
            msg.DUP_PROOF_CHANNELS(),
            str(header.get("channel_mode") or "").replace("_", " ").capitalize(),
        ),
        (
            msg.DUP_PROOF_LEVEL(),
            f"{_metric(level)} LUFS"
            if isinstance(level := decoded.get("loudness_lufs"), int | float)
            else "",
        ),
    )
    return tuple((key, str(value)) for key, value in facts if value)


def _deciding_fact(
    winner: Mapping[str, Any],
    runner_up: Mapping[str, Any],
    format_duration: Callable[[float], str],
) -> tuple[str, str]:
    criterion = str(winner.get("decided_by") or "")
    stage = str(winner.get("deciding_stage") or criterion)
    reason = ahead_sentence(stage)
    if not runner_up:
        return "", reason

    # The ranking supplies the outcome. A chip requires the deciding fact to be visible
    # on both cards and different at their display precision.
    match criterion:
        case "tags" if _tag_facts(winner) != _tag_facts(runner_up):
            return "Tags", reason
        case "bitrate" if (
            not _lossless(winner)
            and not _lossless(runner_up)
            and _bitrate(winner) != _bitrate(runner_up)
        ):
            return "Quality", reason
        case "lossless" | "format_class" | "authenticity" if _lossless(winner) != _lossless(
            runner_up
        ):
            return "Quality", reason
        case "integrity" if stage == "integrity.errors":
            left = _mapping(_profile(winner).get("decoded")).get("decode_errors")
            right = _mapping(_profile(runner_up).get("decoded")).get("decode_errors")
            if type(left) is int and type(right) is int and left != right:
                return "Decoded audio", reason
        case "location" if copy_heading(str(winner["path"])) != copy_heading(
            str(runner_up["path"])
        ):
            return "Folder", reason
        case "standard_name" if file_name(str(winner["path"])) != file_name(str(runner_up["path"])):
            return "File", reason
    return "", reason


def _duration_difference(member: Mapping[str, Any], keeper: Mapping[str, Any]) -> str:
    measured = member.get("duration_seconds")
    reference = keeper.get("duration_seconds")
    if not (
        isinstance(measured, int | float)
        and isinstance(reference, int | float)
        and isfinite(measured)
        and isfinite(reference)
    ):
        return ""
    delta = round(round(measured, 1) - round(reference, 1), 1)
    if not delta:
        return ""
    change = msg.DUP_PROOF_LONGER if delta > 0 else msg.DUP_PROOF_SHORTER
    return change(seconds=display_number(abs(delta), decimals=1))


def _carried_plays(user_data: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Attribute plays to source copies only when the saved plan supports exact counts."""
    by_path: dict[str, int] = {}
    for carry in user_data:
        plan = _mapping(carry.get("plex"))
        added = plan.get("plays_to_add")
        if not carry.get("carries") or type(added) is not int or added <= 0:
            continue
        sources = {
            copy_key(str(source.get("path") or "")): count
            for source in _entries(plan.get("sources"))
            if source.get("rating_key")
            and type(count := source.get("view_count")) is int
            and count > 0
        }
        if len(sources) == 1 and added <= sum(sources.values()) and not plan.get("shared_identity"):
            by_path[next(iter(sources))] = added
        elif sum(sources.values()) == added and not plan.get("shared_identity"):
            by_path.update(sources)
    return by_path


def _carried_ratings(user_data: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """The removed copies whose rating is the value chosen by the Plex carry plan."""
    by_path: dict[str, float] = {}
    for carry in user_data:
        plan = _mapping(carry.get("plex"))
        rating = _mapping(plan.get("rating"))
        after = rating.get("after")
        if (
            not carry.get("carries")
            or not isinstance(after, int | float)
            or isinstance(after, bool)
            or not isfinite(after)
            or after <= 0
            or after == rating.get("before")
        ):
            continue
        for source in _entries(plan.get("sources")):
            if (
                source.get("rating_key")
                and not source.get("shared_identity")
                and source.get("user_rating") == after
            ):
                by_path[copy_key(str(source.get("path") or ""))] = float(after)
    return by_path


def _compilation(member: Mapping[str, Any]) -> bool:
    return bool(
        compilation_reasons(
            album=str(member.get("album") or "").strip(), album_artist=member.get("album_artist")
        )
    )


def tags_text(member: Mapping[str, Any]) -> str:
    state, place, reviewed = _tag_facts(member)
    parts = [state()]
    if place is not None:
        parts.append(place())
    if reviewed:
        parts.append(msg.DUP_PROOF_VERIFIED())
    return " · ".join(parts)


def _tag_facts(member: Mapping[str, Any]) -> tuple[Message, Message | None, bool]:
    """How complete the copy's tags are and which album they place it on."""

    title, artist, album = (
        str(member.get(key) or "").strip() for key in ("title", "artist", "album")
    )
    if title and artist and album:
        words = msg.DUP_PROOF_COMPLETE
    elif title and artist:
        words = msg.DUP_PROOF_PARTIAL
    elif title or artist:
        words = msg.DUP_PROOF_INCOMPLETE
    else:
        words = msg.DUP_PROOF_MISSING_TAGS
    place = None
    if album:
        compilation = compilation_reasons(album=album, album_artist=member.get("album_artist"))
        place = msg.DUP_PROOF_COMPILATION if compilation else msg.DUP_PROOF_ALBUM
    return words, place, member.get("tag_status") in {"written", "verified"}


def length_text(member: Mapping[str, Any], format_duration: Callable[[float], str]) -> str:
    seconds = member.get("duration_seconds")
    if not isinstance(seconds, int | float) or isinstance(seconds, bool):
        return "—"
    return format_duration(float(seconds))


def stars(rating: object) -> str:
    """A Plex rating (0-10) in words: "4 stars", "4.5 stars"."""

    if not isinstance(rating, int | float) or isinstance(rating, bool) or rating <= 0:
        return msg.DUP_PROOF_NO_STARS()
    value = rating / 2
    message = msg.DUP_PROOF_STAR if value == 1 else msg.DUP_PROOF_STARS
    return message(value=_metric(value))


def plays(count: object) -> str:
    if type(count) is not int or count < 0:
        return msg.DUP_PROOF_UNMEASURED()
    return msg.DUP_PROOF_NO_PLAYS() if count == 0 else msg.DUP_PROOF_PLAYS(n=count)


def not_removable_text(item: Mapping[str, Any], messages: Mapping[str, str]) -> str:
    """Why nothing is removed from a group (empty when it can be removed)."""

    codes = [str(code) for code in item.get("not_removable") or []]
    codes.extend(str(entry.get("code")) for entry in _entries(item.get("refused")))
    words = [messages.get(code, "") for code in dict.fromkeys(codes) if code]
    words = [text for text in words if text]
    return " ".join(words)


@dataclass(frozen=True, slots=True)
class CopyView:
    """One copy of the comparison."""

    path: str
    keep: bool
    tag: str
    heading: str
    file: str
    quality: str
    length: str
    tags: str
    cover: str
    plex: str
    # The ranking kept it (or the album rule kept it with the best copy).
    ranked_keep: bool = False
    # Shown with "Remove this copy" checked (the user may clear it to keep the copy).
    removable: bool = False
    decoded: str = ""
    needs_analysis: bool = False
    chosen_by_user: bool = False
    waveform: tuple[float, ...] | None = None
    format_line: str = ""
    bitrate: int = 0
    lossless: bool = False
    deciding_field: str = ""
    deciding_fact: str = ""
    duration_difference: str = ""
    plex_difference: str = ""
    compilation: bool = False
    size: str = ""
    reason: str = ""
    cover_revision: int | None = None
    encoding_facts: tuple[tuple[str, str], ...] = ()
    quality_short: str = ""
    tags_short: str = ""
    rate: str = ""
    sound: str = ""
    errors: str = ""
    quality_score: int | None = None
    tags_score: int | None = None
    plex_score: tuple[float, int] | None = None
    size_score: int | None = None
    sound_score: int | None = None


@dataclass(frozen=True, slots=True)
class GroupView:
    """One group of copies: the title, the copies (the kept copy first) and the reasons."""

    group_id: str
    title: str
    artist: str
    proof: str
    copies: tuple[CopyView, ...]
    why: WhyView
    removable: bool
    note: str = ""
    # The whole-album rule decided the group: another copy cannot be chosen.
    album_decided: bool = False
    bytes_freed: int | None = None
    album_cluster_id: str | None = None
    paths: tuple[str, ...] = field(default=())
    open_album_override: bool = False
    remember: bool = False
    keep_all: bool = False
    changed: bool = False
    album_paths: tuple[str, ...] = ()
    follows: str = ""
    unticked: frozenset[str] = frozenset()


def plex_words(
    path: str,
    *,
    kept: bool,
    user_data: Sequence[Mapping[str, Any]],
    plex_status: str | None,
) -> str:
    """The copy's Plex rating and plays, and whether the removal carries them to the kept copy."""

    if plex_status in {"off", "plex_off", "not_configured"}:
        return msg.DUP_PROOF_NO_PLEX()
    if plex_status == "unreadable":
        return msg.DUP_PROOF_PLEX_FAILED()
    key = copy_key(path)
    for carry in user_data:
        if kept and copy_key(str(carry.get("target_path") or "")) == key:
            target = _mapping(carry.get("plex_target"))
            if not target:
                return msg.DUP_PROOF_PLEX_ABSENT()
            return f"{stars(target.get('user_rating'))} · {plays(target.get('view_count'))}"
        if kept:
            continue
        plan = _mapping(carry.get("plex"))
        for source in _entries(plan.get("sources")):
            if copy_key(str(source.get("path") or "")) != key:
                continue
            if not source.get("rating_key"):
                return msg.DUP_PROOF_PLEX_ABSENT()
            rating = source.get("user_rating")
            count = source.get("view_count")
            return f"{stars(rating)} · {plays(count)}"
    return msg.DUP_PLEX_UNKNOWN()


def _plex_score(
    path: str, data: Sequence[Mapping[str, Any]], status: str | None
) -> tuple[float, int] | None:
    if status in {"off", "plex_off", "not_configured", "unreadable"}:
        return None
    for carry in data:
        target = _mapping(carry.get("plex_target"))
        sources = _entries(_mapping(carry.get("plex")).get("sources"))
        for item in (target, *sources):
            source = carry.get("target_path") if item is target else item.get("path")
            if copy_key(str(source or "")) == copy_key(path) and (
                item is target or item.get("rating_key")
            ):
                rating, count = item.get("user_rating"), item.get("view_count")
                if isinstance(rating, int | float) and isinstance(count, int):
                    return (float(rating), count)
    return None


def _sound(decoded: Mapping[str, Any]) -> str:
    values = []
    if cutoff := decoded.get("cutoff_hz"):
        values.append(msg.DUP_PROOF_LIMIT(cutoff=display_number(float(cutoff) / 1000, decimals=1)))
    if (dynamic := decoded.get("dynamic_range_db")) is not None:
        values.append(f"DR {display_number(float(dynamic), decimals=1)} dB")
    return " · ".join(values)


def decoded_summary(member: Mapping[str, Any]) -> str:
    quality = _mapping(member.get("quality"))
    decoded = _mapping(_mapping(quality.get("profile")).get("decoded"))
    if not decoded:
        return msg.DUP_PROOF_UNMEASURED()
    words: list[str] = []
    if cutoff := decoded.get("cutoff_hz"):
        words.append(msg.DUP_PROOF_LIMIT(cutoff=display_number(float(cutoff) / 1000, decimals=1)))
    errors = decoded.get("decode_errors")
    if isinstance(errors, int):
        words.append(msg.DUP_PROOF_ERRORS(n=errors) if errors else msg.DUP_PROOF_NO_ERRORS())
    if (level := decoded.get("loudness_lufs")) is not None:
        words.append(f"{display_number(float(level), decimals=1)} LUFS")
    if (dynamic := decoded.get("dynamic_range_db")) is not None:
        words.append(f"DR {display_number(float(dynamic), decimals=1)} dB")
    return " \u00b7 ".join(words)


def _legacy_count(message: Message, **values: object) -> str:
    """These original English labels used ungrouped integers, even above 999."""
    return message(**values) if viewing_draft() else message.text.format(**values)


def group_view(
    item: Mapping[str, Any],
    *,
    format_duration: Callable[[float], str],
    covers: Mapping[str, str] | None = None,
    preview_group: Mapping[str, Any] | None = None,
    plex_status: str | None = None,
    refusal_messages: Mapping[str, str] | None = None,
    unchecked: frozenset[str] = frozenset(),
    ticked: frozenset[str] = frozenset(),
) -> GroupView:
    """The comparison of one audited group (``item``), with the preview's facts when known.

    ``preview_group`` is the group of ``library.duplicates.remove.preview`` for the copies now
    named (it says what the removal carries and who chose the kept copy); ``covers`` maps a
    path to its cover's size in words; ``unchecked`` are the copies the user keeps too, and
    ``ticked`` those they made themselves and want to remove.
    """

    source = preview_group or item
    # A removal plan supplies the actual kept copy and reasons, while the comparison
    # currently supplies the ranking steps and decoded-audio evidence.
    ranking = _mapping(source.get("ranking")) or _mapping(item.get("ranking"))
    playlist_membership = _mapping(source.get("playlists"))
    ranked_members = _entries(source.get("members")) or _entries(item.get("members"))
    members = list(ranked_members)
    if preview_group is None:
        # 0.9.11: until the plan is there, a copy that the person made goes when they ticked it.
        going = {copy_key(path) for path in ticked}
        members = [
            {**member, "kept": copy_key(str(member.get("path") or "")) not in going}
            if member.get("own_copy_of")
            else member
            for member in members
        ]
    known = {copy_key(str(member.get("path") or "")) for member in members}
    # Copies left out of the preview (the user keeps them) still show, from the audit.
    for member in _entries(item.get("members")):
        if copy_key(str(member.get("path") or "")) not in known:
            members.append({**member, "kept": True})
    user_data = _entries(source.get("user_data"))
    covers = covers or {}
    ranked = {
        copy_key(str(member.get("path") or "")): member
        for member in ranked_members
        if member.get("kept")
    }
    kept_by = str(source.get("kept_by") or item.get("kept_by") or "ranking")
    best = str(source.get("kept_path") or item.get("kept_path") or "")
    by_path = {copy_key(str(member.get("path") or "")): member for member in members}
    best_member = by_path.get(copy_key(best), {})
    format_keepers = {
        _lossless(member): member for member in reversed(members) if member.get("kept")
    }
    if best_member:
        format_keepers[_lossless(best_member)] = best_member
    runners_up: dict[str, Mapping[str, Any]] = {}
    for member in ranked_members:
        if not member.get("kept"):
            successor = copy_key(str(member.get("successor_path") or ""))
            if not successor and len(ranked) == 1:
                successor = next(iter(ranked))
            runners_up.setdefault(successor, member)
    removable = bool(source.get("removable"))
    note = not_removable_text(source, refusal_messages or {}) if not removable else ""
    if ticked and preview_group is None:
        note = ""  # the plan for the ticked copy is on its way
    why = why_view(
        item, preview_group=preview_group, members=members, unchecked=unchecked, held=note
    )
    carried_plays = _carried_plays(user_data)
    carried_ratings = _carried_ratings(user_data)
    unchecked_keys = {copy_key(path) for path in unchecked}
    can_choose_own = item.get("not_removable") == ["own_copies"]
    mixed_formats = len({_lossless(member) for member in members}) > 1
    copies: list[CopyView] = []
    for member in members:
        path = str(member.get("path") or "")
        key = copy_key(path)
        kept = (
            (not item.get("removable", True) and not can_choose_own)
            or bool(member.get("kept"))
            or key in unchecked_keys
        )
        song = str(member.get("own_copy_of") or "")
        if song and kept:
            tag = msg.DUP_PROOF_OWN_COPY(name=file_name(song))
        elif key == copy_key(best):
            tag = msg.DUP_PROOF_CHOSEN() if kept_by == "you" else msg.DUP_PROOF_BEST()
        elif kept:
            tag = msg.DUP_PROOF_ALSO()
        else:
            tag = msg.DUP_CARD_REMOVE_CHECK()
        if ranking and kept and key in ranked and kept_by != "you" and not song:
            if member.get("decided_by") == "album":
                tag = msg.DUP_PROOF_WHOLE()
            else:
                tag = (
                    msg.DUP_PROOF_BEST_LOSSLESS()
                    if member.get("lossless")
                    else msg.DUP_PROOF_BEST_LOSSY()
                )
        if (
            mixed_formats
            and not song
            and kept
            and key in ranked
            and kept_by != "you"
            and member.get("decided_by") != "album"
        ):
            tag = msg.DUP_LISTEN_BADGE()
        plex = plex_words(path, kept=kept, user_data=user_data, plex_status=plex_status)
        if playlists := playlist_membership.get(path):
            plex += " · " + _legacy_count(msg.DUP_PROOF_PLAYLISTS, n=len(playlists))
        profile = _profile(member)
        header = _mapping(profile.get("header"))
        lossless = _lossless(member)
        successor = copy_key(str(member.get("successor_path") or ""))
        keeper = by_path.get(successor) if kept_by != "you" or preview_group is not None else None
        reference = keeper or format_keepers.get(lossless, best_member)
        deciding_field, deciding_fact = (
            _deciding_fact(ranked[key], runners_up.get(key, {}), format_duration)
            if kept and key in ranked and kept_by != "you" and not song
            else ("", "")
        )
        added_plays = carried_plays.get(key, 0) if not kept else 0
        plex_notes = []
        if added_plays:
            plex_notes.append(msg.DUP_PROOF_CARRY_PLAYS(n=added_plays))
        if not kept and (rating := carried_ratings.get(key)) is not None:
            plex_notes.append(msg.DUP_PROOF_CARRY_STARS(rating=stars(rating)))
        plex_difference = " · ".join(plex_notes)
        revision = member.get("modified_time_ns")
        decoded = _mapping(profile.get("decoded"))
        errors = decoded.get("decode_errors")
        sample = member.get("sample_rate") or header.get("sample_rate")
        size = member.get("size_bytes")
        state, place, reviewed = _tag_facts(member)
        tags = state()
        if reviewed:
            tags += " · " + msg.DUP_PROOF_VERIFIED()
        elif place:
            tags += " · " + place()
        quality = quality_text(member)
        short_quality = quality.split(" · ")[0]
        if lossless or _bitrate(member):
            short_quality = " · ".join(quality.split(" · ")[:2])
        elif not _made_from(member):
            short_quality += " · " + msg.DUP_PROOF_UNMEASURED()
        copies.append(
            CopyView(
                path=path,
                keep=kept,
                tag=tag,
                heading=copy_heading(path),
                file=file_name(path),
                quality=quality,
                quality_short=short_quality,
                tags_short=tags,
                rate=f"{_metric(sample / 1000)} kHz"
                if isinstance(sample, int | float) and sample > 0
                else "",
                sound=_sound(decoded),
                errors=(msg.DUP_PROOF_ERRORS(n=errors) if errors else msg.DUP_PROOF_NO_ERRORS())
                if isinstance(errors, int)
                else "",
                quality_score=_bitrate(member) if not lossless and _bitrate(member) else None,
                sound_score=-errors if isinstance(errors, int) else None,
                tags_score=4 * int(reviewed)
                + sum(bool(member.get(k)) for k in ("artist", "title", "album")),
                plex_score=_plex_score(path, user_data, plex_status),
                size_score=-size if isinstance(size, int) and size > 0 else None,
                length=length_text(member, format_duration),
                tags=tags_text(member),
                cover=covers.get(key, "…"),
                plex=plex,
                decoded=decoded_summary(member) if ranking else "",
                needs_analysis=bool(ranking and not _mapping(profile.get("decoded"))),
                chosen_by_user=kept_by == "you" and key == copy_key(best),
                ranked_keep=key in ranked,
                removable=(can_choose_own and bool(song))
                or (
                    bool(item.get("removable", True))
                    and (not kept or key in unchecked_keys or bool(song))
                ),
                format_line=_format_line(member, header),
                bitrate=_bitrate(member),
                lossless=lossless,
                deciding_field=deciding_field,
                deciding_fact=deciding_fact,
                duration_difference=_duration_difference(member, reference) if not kept else "",
                plex_difference=plex_difference,
                compilation=not kept and _compilation(member) and not _compilation(reference),
                size=megabytes(member["size_bytes"]) if member.get("size_bytes") else "",
                # The chip beside the deciding fact says the rest of it.
                reason=why.reason(path) or ("" if deciding_field else deciding_fact),
                cover_revision=revision if type(revision) is int else None,
                encoding_facts=_encoding_facts(profile),
            )
        )
    if mixed_formats:
        note = f"{note} {msg.DUP_BY_EAR()}".strip()
    # A tick must not change a copy's number, even if the preview omits it.
    order = {copy_key(str(m.get("path"))): i for i, m in enumerate(_entries(item.get("members")))}
    copies.sort(
        key=lambda copy: (
            copy_key(copy.path) != copy_key(best),
            copy.removable,
            order.get(copy_key(copy.path), len(order)),
        )
    )
    lead = next(
        (member for member in _entries(item.get("members")) if member.get("kept")),
        _entries(item.get("members"))[0] if _entries(item.get("members")) else {},
    )
    return GroupView(
        group_id=str(item.get("group_id") or ""),
        title=str(
            lead.get("title") or file_name(str(lead.get("path") or "")) or msg.DUP_PROOF_UNTITLED()
        ),
        artist=str(lead.get("artist") or msg.DUP_PROOF_UNKNOWN_ARTIST()),
        proof=_PROOF_WORDS.get(str(item.get("proof_kind") or ""), msg.DUP_PROOF_FALLBACK)(),
        copies=tuple(copies),
        why=why,
        removable=removable,
        note=note,
        album_decided=str(item.get("album_rule") or "") in {"whole_album", "album_vs_album"},
        bytes_freed=combined_size([source.get("bytes_freed")]),
        album_cluster_id=item.get("album_cluster_id") or None,
        paths=tuple(str(member.get("path") or "") for member in _entries(item.get("members"))),
    )


def list_entry(item: Mapping[str, Any], *, artist_only: bool = False) -> tuple[str, str]:
    """A group in the groups list: the song, then "artist · N copies · X to free"."""

    members = _entries(item.get("members"))
    lead = next((member for member in members if member.get("kept")), members[0] if members else {})
    title = str(
        lead.get("title") or file_name(str(lead.get("path") or "")) or msg.DUP_PROOF_UNTITLED()
    )
    artist = str(lead.get("artist") or msg.DUP_PROOF_UNKNOWN_ARTIST())
    if artist_only:
        return title, artist
    detail = _legacy_count(msg.DUP_PROOF_COPIES, artist=artist, n=len(members))
    if item.get("removable"):
        detail += " · " + msg.DUP_CARD_SAVING(size=megabytes(item.get("bytes_freed")))
    else:
        detail += " · " + msg.DUP_PROOF_KEPT()
    return title, detail


def group_sort_cells(
    item: Mapping[str, Any], title: str, displayed: tuple[str, ...]
) -> tuple[str, int, tuple[str, ...]]:
    """Never infer counts or saved sort order from a translated column."""
    count = len(_entries(item.get("members")))
    if viewing_draft():
        with using_catalog(load_catalog("en")):
            title, _ = list_entry(item, artist_only=True)
            displayed = group_table_cells(item)
    return title, count, displayed[1:-1]


def group_table_cells(item: Mapping[str, Any]) -> tuple[str, ...]:
    members = _entries(item.get("members"))
    kept: list[str] = []
    removed: list[str] = []
    for member in members:
        words = quality_text(member)
        if item.get("pattern") == "identical_files":
            words = copy_heading(str(member.get("path") or ""))
        (kept if member.get("kept") else removed).append(words)
    if not item.get("removable"):
        removed = []
    return (
        display_number(len(members)) if viewing_draft() else str(len(members)),
        ", ".join(kept) or msg.DUP_PROOF_EVERY(),
        ", ".join(removed) or msg.DUP_PROOF_NONE(),
        decided_words(item),
        msg.DUP_PAGE_READ_PREVIEW() if removed else msg.DUP_PROOF_NONE(),
        megabytes(item.get("bytes_freed"))
        if removed and item.get("bytes_freed") != 0
        else msg.DUP_PROOF_NONE(),
    )


def removal_preview_refusal(preview: Mapping[str, Any]) -> str | None:
    """Why a planned removal cannot be offered for confirmation."""

    if companion_refusal := preview.get("companion_refusal"):
        return str(companion_refusal)
    destinations = _mapping(preview.get("removal_destinations"))
    if any(
        destinations.get(path) not in REMOVAL_DESTINATION_LABELS
        for group in _entries(preview.get("groups"))
        for path in group.get("remove_paths") or []
    ):
        return msg.DUP_PROOF_DESTINATION_ERROR()
    capacity = _mapping(preview.get("recovery_capacity"))
    needs_recovery = (
        preview.get("recovery_need")
        or preview.get("companions")
        or "managed_recovery" in destinations.values()
    )
    if capacity.get("allowed") is False or (needs_recovery and capacity.get("allowed") is not True):
        return str(capacity.get("message") or msg.DUP_PROOF_SPACE_ERROR())
    return None


def trash_label() -> str:
    return msg.DUP_INFO_BIN() if sys.platform == "win32" else msg.DUP_INFO_TRASH()


def removal_destination(code: str) -> str:
    if code == "windows_recycle_bin":
        return trash_label()
    if code == "managed_recovery":
        return msg.DUP_INFO_RECOVERY()
    return code


def removal_destination_summary(preview: Mapping[str, Any]) -> str:
    """Counts for the audio copies and companions named by this removal preview."""

    audio = Counter(_mapping(preview.get("removal_destinations")).values())
    companions = Counter(entry.get("destination") for entry in _entries(preview.get("companions")))
    words: list[str] = []
    for counts, label in ((audio, msg.DUP_INFO_AUDIO), (companions, msg.DUP_INFO_COMPANION)):
        for code in REMOVAL_DESTINATION_LABELS:
            if count := counts[code]:
                destination = removal_destination(code)
                if code == "managed_recovery" and not viewing_draft():
                    destination = destination.lower()
                words.append(label(n=count, destination=destination))
    return " · ".join(words)


def video_tracks_left_out(document: Mapping[str, Any]) -> int:
    """0.8.61: how many files a comparison left out because they hold a video track (a saved
    comparison keeps it in its summary, a page in its result)."""

    found = _mapping(document.get("video_tracks")) or _mapping(
        _mapping(document.get("summary")).get("video_tracks")
    )
    try:
        return max(0, int(found.get("left_out") or 0))
    except (TypeError, ValueError):
        return 0


def video_tracks_unknown(document: Mapping[str, Any]) -> int:
    """0.8.62 (T0994): how many of the files left out could not be checked for a video track
    (their tracks could not be read)."""

    found = _mapping(document.get("video_tracks")) or _mapping(
        _mapping(document.get("summary")).get("video_tracks")
    )
    try:
        return max(0, int(found.get("unknown") or 0))
    except (TypeError, ValueError):
        return 0


def video_note_text(count: int, unknown: int = 0) -> str:
    """The Duplicates page's note on the files it left out, in plain words (0.8.62: with those
    left out until they can be checked)."""

    videos = max(0, count - unknown)
    parts: list[str] = []
    if videos:
        parts.append(msg.DUP_INFO_VIDEO(n=videos))
    if unknown > 0:
        parts.append(msg.DUP_INFO_VIDEO_UNKNOWN(n=unknown))
    return " ".join(parts)


def removal_title(files_removed: int) -> str:
    """The same file count on the comparison action and its confirmation."""
    return msg.DUP_INFO_REMOVE(n=files_removed)


def summary_text(
    items: Sequence[Mapping[str, Any]], preview: Mapping[str, Any] | None = None
) -> str:
    """The groups shown and, when ready, the selected removal's destinations."""

    count = len(items)
    freed = combined_size(item.get("bytes_freed") for item in items if item.get("removable"))
    summary = msg.DUP_INFO_GROUPS(n=count, size=megabytes(freed))
    if preview is not None and (destinations := removal_destination_summary(preview)):
        summary += " · " + msg.DUP_INFO_SELECTED(destinations=destinations)
    return summary


def byte_check_text(result: Mapping[str, Any], copies: int) -> str:
    """The exact-byte check of a group's copies in words."""

    if result.get("cancelled"):
        return msg.DUP_INFO_CANCELLED()
    groups = _entries(result.get("exact_groups"))
    stale = len(result.get("stale_paths") or [])
    unavailable = len(result.get("unavailable_paths") or [])
    largest = max((len(group.get("members") or []) for group in groups), default=0)
    if largest == copies and copies:
        words = _legacy_count(msg.DUP_INFO_ALL, copies=copies)
    elif largest >= 2:
        words = _legacy_count(msg.DUP_INFO_SOME, largest=largest, copies=copies)
    else:
        words = msg.DUP_INFO_NONE()
    if stale:
        words += " " + msg.DUP_INFO_CHANGED(n=stale)
    if unavailable:
        words += " " + msg.DUP_INFO_UNAVAILABLE(n=unavailable)
    # 0.8.62 (T0994): the copies Duplicates leaves out are not checked.
    left_out = len(result.get("left_out_video_paths") or [])
    if left_out:
        words += " " + msg.DUP_INFO_OMITTED(n=left_out)
    return words


__all__ = [
    "KEEP_ALSO",
    "KEEP_CHOSEN",
    "KEEP_RANKED",
    "REMOVAL_DESTINATION_LABELS",
    "REMOVE",
    "TRASH_LABEL",
    "CopyView",
    "GroupView",
    "byte_check_text",
    "combined_size",
    "copy_heading",
    "group_view",
    "list_entry",
    "megabytes",
    "plex_words",
    "quality_text",
    "removal_destination_summary",
    "removal_preview_refusal",
    "stars",
    "summary_text",
    "tags_text",
    "video_note_text",
    "video_tracks_left_out",
    "video_tracks_unknown",
]
