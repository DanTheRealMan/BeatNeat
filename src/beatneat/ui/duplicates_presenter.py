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

import re
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from math import isfinite
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Final

from beatneat.domain.duplicate_copies import compilation_reasons, criterion_label

KEEP_RANKED: Final = "Keep · best copy"
KEEP_CHOSEN: Final = "Keep · your choice"
KEEP_ALSO: Final = "Keep · also kept"
REMOVE: Final = "Remove this copy"
TRASH_LABEL: Final = "Recycle Bin" if sys.platform == "win32" else "Trash"
REMOVAL_DESTINATION_LABELS: Final[Mapping[str, str]] = {
    "windows_recycle_bin": TRASH_LABEL,
    "managed_recovery": "Recovery folder",
}
CHOSEN_SENTENCE: Final = "You chose this copy."
# A setting key or a rule code in parentheses ("(duplicate_copies_keep_per_format_class)",
# "ruling dc"): the comparison names settings by their Settings labels, never by key.
_SETTING_KEY: Final = re.compile(r"\s*\((?:[a-z0-9]+_)+[a-z0-9]+\)")
_RULE_CODE: Final = re.compile(r",?\s*ruling [a-z]{1,3}\b")
_PROOF_WORDS: Final[Mapping[str, str]] = {
    "identical_file": "Identical files",
    "identical_audio": "Identical audio",
    "same_fingerprint": "The same fingerprint",
    "matching_fingerprint": "Matching fingerprints",
    "same_recording": "The same reviewed recording",
}
_LOSSLESS_FORMATS: Final = frozenset({"flac", "ape", "wav", "wv", "aif", "aiff"})


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, Any]]:
    return (
        [entry for entry in value if isinstance(entry, Mapping)] if isinstance(value, list) else []
    )


def megabytes(value: object) -> str:
    number = value if isinstance(value, int | float) and not isinstance(value, bool) else 0
    if number >= 1_000_000_000:
        return f"{number / 1_000_000_000:,.1f} GB"
    return f"{number / 1_000_000:,.1f} MB"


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


def quality_text(member: Mapping[str, Any]) -> str:
    """Format · bit rate · sample rate ("MP3 · 192 kbps · 44.1 kHz"; lossless says so)."""

    fmt = str(member.get("format") or "?").casefold()
    parts = [fmt.upper()]
    if member.get("lossless") or fmt in _LOSSLESS_FORMATS:
        parts.append("lossless")
    elif member.get("bitrate_kbps"):
        parts.append(f"{member['bitrate_kbps']} kbps")
    rate = member.get("sample_rate")
    if isinstance(rate, int | float) and rate:
        parts.append(f"{rate / 1000:g} kHz")
    return " · ".join(parts)


def _profile(member: Mapping[str, Any]) -> Mapping[str, Any]:
    return _mapping(_mapping(member.get("quality")).get("profile"))


def _lossless(member: Mapping[str, Any]) -> bool:
    return (
        bool(member.get("lossless")) or str(member.get("format") or "").lower() in _LOSSLESS_FORMATS
    )


def _bitrate(member: Mapping[str, Any]) -> int:
    rate = member.get("bitrate_kbps")
    return rate if type(rate) is int and rate > 0 else 0


def _format_line(member: Mapping[str, Any], header: Mapping[str, Any]) -> str:
    name = str(member.get("format") or "Unknown format").upper()
    bits = header.get("bits_per_sample")
    if _lossless(member):
        parts = [f"{name} lossless"]
        if type(bits) is int and bits > 0:
            parts.append(f"{bits}-bit")
    else:
        parts = [f"{name} {rate} kbps" if (rate := _bitrate(member)) else name]
    sample = member.get("sample_rate") or header.get("sample_rate")
    if isinstance(sample, int | float) and isfinite(sample) and sample > 0:
        parts.append(f"{sample / 1000:g} kHz")
    return " · ".join(parts)


def _encoding_facts(profile: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    header = _mapping(profile.get("header"))
    decoded = _mapping(profile.get("decoded"))
    facts = (
        ("Encoder", header.get("encoder")),
        (
            "Mode",
            {"cbr": "Constant bit rate", "vbr": "Variable bit rate", "abr": "Average bit rate"}.get(
                str(header.get("bitrate_mode") or "")
            ),
        ),
        ("Channels", str(header.get("channel_mode") or "").replace("_", " ").capitalize()),
        (
            "Loudness",
            f"{level:g} LUFS"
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
    reason = criterion_label(stage)
    if not runner_up:
        return "", reason

    # The ranking supplies the outcome. A chip requires the deciding fact to be visible
    # on both cards and different at their display precision.
    match criterion:
        case "tags" if tags_text(winner) != tags_text(runner_up):
            return "Tags", reason
        case "bitrate" if (
            not _lossless(winner)
            and not _lossless(runner_up)
            and _bitrate(winner) != _bitrate(runner_up)
        ):
            return "Quality", reason
        case "lossless" | "format_class" if _lossless(winner) != _lossless(runner_up):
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
    return f"{abs(delta):,.1f} s {'longer' if delta > 0 else 'shorter'}" if delta else ""


def _carried_plays(user_data: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Attribute plays to source copies only when the saved plan supports exact counts."""
    by_path: dict[str, int] = {}
    for carry in user_data:
        plan = _mapping(carry.get("plex"))
        added = plan.get("plays_to_add")
        if not carry.get("carries") or type(added) is not int or added <= 0:
            continue
        sources = {
            str(source.get("path") or "").casefold(): count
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
                by_path[str(source.get("path") or "").casefold()] = float(after)
    return by_path


def _compilation(member: Mapping[str, Any]) -> bool:
    return bool(
        compilation_reasons(
            album=str(member.get("album") or "").strip(), album_artist=member.get("album_artist")
        )
    )


def tags_text(member: Mapping[str, Any]) -> str:
    """How complete the copy's tags are and which album they place it on."""

    title, artist, album = (
        str(member.get(key) or "").strip() for key in ("title", "artist", "album")
    )
    if title and artist and album:
        words = "complete"
    elif title and artist:
        words = "title and artist only"
    elif title or artist:
        words = "incomplete"
    else:
        words = "no title or artist"
    if album:
        compilation = compilation_reasons(album=album, album_artist=member.get("album_artist"))
        words += " · compilation album" if compilation else " · on its album"
    if member.get("tag_status") in {"written", "verified"}:
        words += " · reviewed"
    return words


def length_text(member: Mapping[str, Any], format_duration: Callable[[float], str]) -> str:
    seconds = member.get("duration_seconds")
    if not isinstance(seconds, int | float) or isinstance(seconds, bool):
        return "—"
    return format_duration(float(seconds))


def stars(rating: object) -> str:
    """A Plex rating (0-10) in words: "4 stars", "4.5 stars"."""

    if not isinstance(rating, int | float) or isinstance(rating, bool) or rating <= 0:
        return "no rating"
    value = rating / 2
    shown = f"{value:g}"
    return f"{shown} star" if value == 1 else f"{shown} stars"


def plays(count: object) -> str:
    number = count if isinstance(count, int) and not isinstance(count, bool) else 0
    return "no plays" if number == 0 else "1 play" if number == 1 else f"{number:,} plays"


def ranking_reason(item: Mapping[str, Any]) -> str:
    """Why the group's copy is kept, in plain words: the user's choice or the ranking's."""

    text = str(item.get("kept_because") or "").strip()
    text = _RULE_CODE.sub("", _SETTING_KEY.sub("", text)).strip()
    if item.get("kept_by") == "you":
        # "You chose this copy." and, with one copy per format class, the other class's kept
        # copy ("…; Love Shack.mp3 is kept as the best MP3 copy.").
        return text if text.startswith(CHOSEN_SENTENCE[:-1]) else CHOSEN_SENTENCE
    return text or "The ranking keeps the copy with the best audio, then the preferred place."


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


@dataclass(frozen=True, slots=True)
class GroupView:
    """One group of copies: the title, the copies (the kept copy first) and the reasons."""

    group_id: str
    title: str
    artist: str
    proof: str
    copies: tuple[CopyView, ...]
    why: str
    removable: bool
    note: str = ""
    # The whole-album rule decided the group: another copy cannot be chosen.
    album_decided: bool = False
    bytes_freed: int = 0
    album_cluster_id: str | None = None
    paths: tuple[str, ...] = field(default=())
    ranking_rules: tuple[str, ...] = ()
    ranking_rounds: tuple[Mapping[str, Any], ...] = ()
    open_album_override: bool = False
    user_chose: bool = False


def plex_words(
    path: str,
    *,
    kept: bool,
    user_data: Sequence[Mapping[str, Any]],
    plex_status: str | None,
) -> str:
    """The copy's Plex rating and plays, and whether the removal carries them to the kept copy."""

    if plex_status in {"off", "plex_off", "not_configured"}:
        return "Plex not set up"
    if plex_status == "unreadable":
        return "Plex could not be read"
    key = path.casefold()
    for carry in user_data:
        if kept and str(carry.get("target_path") or "").casefold() == key:
            target = _mapping(carry.get("plex_target"))
            if not target:
                return "not in Plex"
            return f"{stars(target.get('user_rating'))} · {plays(target.get('view_count'))}"
        if kept:
            continue
        plan = _mapping(carry.get("plex"))
        for source in _entries(plan.get("sources")):
            if str(source.get("path") or "").casefold() != key:
                continue
            if not source.get("rating_key"):
                return "not in Plex"
            rating = source.get("user_rating")
            count = source.get("view_count")
            return f"{stars(rating)} · {plays(count)}"
    return "—" if user_data or plex_status is None else "no rating or plays"


def decoded_summary(member: Mapping[str, Any]) -> str:
    quality = _mapping(member.get("quality"))
    decoded = _mapping(_mapping(quality.get("profile")).get("decoded"))
    if not decoded:
        return "Not measured"
    words: list[str] = []
    if cutoff := decoded.get("cutoff_hz"):
        words.append(f"up to {float(cutoff) / 1000:.1f} kHz")
    errors = int(decoded.get("decode_errors") or 0)
    words.append(f"{errors:,} decoder errors" if errors else "No decoder errors")
    if (level := decoded.get("loudness_lufs")) is not None:
        words.append(f"{float(level):.1f} LUFS")
    if (dynamic := decoded.get("dynamic_range_db")) is not None:
        words.append(f"DR {float(dynamic):.1f} dB")
    return " \u00b7 ".join(words)


def group_view(
    item: Mapping[str, Any],
    *,
    format_duration: Callable[[float], str],
    covers: Mapping[str, str] | None = None,
    preview_group: Mapping[str, Any] | None = None,
    plex_status: str | None = None,
    refusal_messages: Mapping[str, str] | None = None,
    unchecked: frozenset[str] = frozenset(),
) -> GroupView:
    """The comparison of one audited group (``item``), with the preview's facts when known.

    ``preview_group`` is the group of ``library.duplicates.remove.preview`` for the copies now
    named (it says what the removal carries and who chose the kept copy); ``covers`` maps a
    path to its cover's size in words; ``unchecked`` are the copies the user keeps too.
    """

    source = preview_group or item
    # A removal plan supplies the actual kept copy and reasons, while the comparison
    # currently supplies the ranking steps and decoded-audio evidence.
    ranking = _mapping(source.get("ranking")) or _mapping(item.get("ranking"))
    playlist_membership = _mapping(source.get("playlists"))
    ranked_members = _entries(source.get("members")) or _entries(item.get("members"))
    members = list(ranked_members)
    known = {str(member.get("path") or "").casefold() for member in members}
    # Copies left out of the preview (the user keeps them) still show, from the audit.
    for member in _entries(item.get("members")):
        if str(member.get("path") or "").casefold() not in known:
            members.append({**member, "kept": True})
    user_data = _entries(source.get("user_data"))
    covers = covers or {}
    ranked = {
        str(member.get("path") or "").casefold(): member
        for member in ranked_members
        if member.get("kept")
    }
    kept_by = str(source.get("kept_by") or item.get("kept_by") or "ranking")
    best = str(source.get("kept_path") or item.get("kept_path") or "")
    by_path = {str(member.get("path") or "").casefold(): member for member in members}
    best_member = by_path.get(best.casefold(), {})
    format_keepers = {
        _lossless(member): member for member in reversed(members) if member.get("kept")
    }
    if best_member:
        format_keepers[_lossless(best_member)] = best_member
    ranking_rounds = tuple(_entries(ranking.get("rounds")))
    runners_up: dict[str, Mapping[str, Any]] = {}
    for member in ranked_members:
        if not member.get("kept"):
            successor = str(member.get("successor_path") or "").casefold()
            if not successor and len(ranked) == 1:
                successor = next(iter(ranked))
            runners_up.setdefault(successor, member)
    carried_plays = _carried_plays(user_data)
    carried_ratings = _carried_ratings(user_data)
    unchecked_keys = {path.casefold() for path in unchecked}
    copies: list[CopyView] = []
    for member in members:
        path = str(member.get("path") or "")
        key = path.casefold()
        kept = bool(member.get("kept")) or key in unchecked_keys
        if key == best.casefold():
            tag = KEEP_CHOSEN if kept_by == "you" else KEEP_RANKED
        elif kept:
            tag = KEEP_ALSO
        else:
            tag = REMOVE
        if ranking and kept and key in ranked and kept_by != "you":
            if member.get("decided_by") == "album":
                tag = "Keep \u00b7 whole album"
            else:
                tag = (
                    "Keep \u00b7 best lossless"
                    if member.get("lossless")
                    else "Keep \u00b7 best lossy"
                )
        plex = plex_words(path, kept=kept, user_data=user_data, plex_status=plex_status)
        if playlists := playlist_membership.get(path):
            plex += f" \u00b7 {len(playlists)} playlists"
        profile = _profile(member)
        header = _mapping(profile.get("header"))
        lossless = _lossless(member)
        successor = str(member.get("successor_path") or "").casefold()
        keeper = by_path.get(successor) if kept_by != "you" or preview_group is not None else None
        reference = keeper or format_keepers.get(lossless, best_member)
        deciding_field, deciding_fact = (
            _deciding_fact(ranked[key], runners_up.get(key, {}), format_duration)
            if kept and key in ranked and kept_by != "you"
            else ("", "")
        )
        added_plays = carried_plays.get(key, 0) if not kept else 0
        plex_notes = []
        if added_plays:
            verb = "carries" if added_plays == 1 else "carry"
            plex_notes.append(f"{plays(added_plays)} {verb} to the kept copy")
        if not kept and (rating := carried_ratings.get(key)) is not None:
            plex_notes.append(f"A rating of {stars(rating)} carries to the kept copy")
        plex_difference = " · ".join(plex_notes)
        revision = member.get("modified_time_ns")
        copies.append(
            CopyView(
                path=path,
                keep=kept,
                tag=tag,
                heading=copy_heading(path),
                file=file_name(path),
                quality=quality_text(member),
                length=length_text(member, format_duration),
                tags=tags_text(member),
                cover=covers.get(key, "…"),
                plex=plex,
                decoded=decoded_summary(member) if ranking else "",
                ranked_keep=key in ranked,
                removable=not kept or key in unchecked_keys,
                format_line=_format_line(member, header),
                bitrate=_bitrate(member),
                lossless=lossless,
                deciding_field=deciding_field,
                deciding_fact=deciding_fact,
                duration_difference=_duration_difference(member, reference) if not kept else "",
                plex_difference=plex_difference,
                compilation=not kept and _compilation(member) and not _compilation(reference),
                size=megabytes(member["size_bytes"]) if member.get("size_bytes") else "",
                reason=str(member.get("quality_reason") or member.get("removed_because") or ""),
                cover_revision=revision if type(revision) is int else None,
                encoding_facts=_encoding_facts(profile),
            )
        )
    copies.sort(key=lambda copy: (copy.path.casefold() != best.casefold(), not copy.keep))
    lead = next(
        (member for member in _entries(item.get("members")) if member.get("kept")),
        _entries(item.get("members"))[0] if _entries(item.get("members")) else {},
    )
    removable = bool(source.get("removable"))
    note = not_removable_text(source, refusal_messages or {}) if not removable else ""
    return GroupView(
        group_id=str(item.get("group_id") or ""),
        title=str(lead.get("title") or file_name(str(lead.get("path") or "")) or "Untitled"),
        artist=str(lead.get("artist") or "Unknown artist"),
        proof=_PROOF_WORDS.get(str(item.get("proof_kind") or ""), "Proven copies"),
        copies=tuple(copies),
        why=ranking_reason(source),
        removable=removable,
        note=note,
        album_decided=str(item.get("album_rule") or "") in {"whole_album", "album_vs_album"},
        bytes_freed=int(source.get("bytes_freed") or 0),
        album_cluster_id=item.get("album_cluster_id") or None,
        paths=tuple(str(member.get("path") or "") for member in _entries(item.get("members"))),
        ranking_rules=tuple(str(rule) for rule in ranking.get("rules", ())),
        ranking_rounds=ranking_rounds,
        user_chose=kept_by == "you",
    )


def list_entry(item: Mapping[str, Any], *, artist_only: bool = False) -> tuple[str, str]:
    """A group in the groups list: the song, then "artist · N copies · X to free"."""

    members = _entries(item.get("members"))
    lead = next((member for member in members if member.get("kept")), members[0] if members else {})
    title = str(lead.get("title") or file_name(str(lead.get("path") or "")) or "Untitled")
    artist = str(lead.get("artist") or "Unknown artist")
    if artist_only:
        return title, artist
    detail = f"{artist} · {len(members)} copies"
    if item.get("removable"):
        detail += f" · {megabytes(item.get('bytes_freed'))} to free"
    else:
        detail += " · kept"
    return title, detail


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
        str(len(members)),
        ", ".join(kept) or "Every copy",
        ", ".join(removed) or "None",
        ranking_reason(item),
        "Read in preview" if removed else "None",
        megabytes(item.get("bytes_freed")) if removed else "None",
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
        return "The app could not verify where to move the copies."
    capacity = _mapping(preview.get("recovery_capacity"))
    needs_recovery = (
        preview.get("recovery_need")
        or preview.get("companions")
        or "managed_recovery" in destinations.values()
    )
    if capacity.get("allowed") is False or (needs_recovery and capacity.get("allowed") is not True):
        return str(
            capacity.get("message") or "The app could not check space in the recovery folder."
        )
    return None


def removal_destination_summary(preview: Mapping[str, Any]) -> str:
    """Counts for the audio copies and companions named by this removal preview."""

    audio = Counter(_mapping(preview.get("removal_destinations")).values())
    companions = Counter(entry.get("destination") for entry in _entries(preview.get("companions")))
    words: list[str] = []
    for counts, singular, plural in (
        (audio, "copy", "copies"),
        (companions, "companion", "companions"),
    ):
        for code, label in REMOVAL_DESTINATION_LABELS.items():
            if count := counts[code]:
                destination = TRASH_LABEL if code == "windows_recycle_bin" else label.lower()
                words.append(f"{count:,} {singular if count == 1 else plural} to the {destination}")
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
    if videos == 1:
        parts.append(
            "1 file with a video track was left out of Duplicates. It stays in Library and is "
            "never grouped, kept or removed as a copy of a song."
        )
    elif videos:
        parts.append(
            f"{videos:,} files with a video track were left out of Duplicates. They stay in "
            "Library and are never grouped, kept or removed as copies of a song."
        )
    if unknown == 1:
        parts.append(
            "1 file could not be checked for a video track, so it is left out until it can be read."
        )
    elif unknown:
        parts.append(
            f"{unknown:,} files could not be checked for a video track, so they are left out "
            "until they can be read."
        )
    return " ".join(parts)


def removal_title(files_removed: int) -> str:
    """The same file count on the comparison action and its confirmation."""
    return "Remove 1 copy" if files_removed == 1 else f"Remove {files_removed:,} copies"


def summary_text(
    items: Sequence[Mapping[str, Any]], preview: Mapping[str, Any] | None = None
) -> str:
    """The groups shown and, when ready, the selected removal's destinations."""

    count = len(items)
    freed = sum(int(item.get("bytes_freed") or 0) for item in items if item.get("removable"))
    groups = "1 group" if count == 1 else f"{count:,} groups"
    summary = f"{groups} · {megabytes(freed)} could be freed"
    if preview is not None and (destinations := removal_destination_summary(preview)):
        summary += f" · Selected removal · {destinations}"
    return summary


def byte_check_text(result: Mapping[str, Any], copies: int) -> str:
    """The exact-byte check of a group's copies in words."""

    if result.get("cancelled"):
        return "The byte check stopped before it finished."
    groups = _entries(result.get("exact_groups"))
    stale = len(result.get("stale_paths") or [])
    unavailable = len(result.get("unavailable_paths") or [])
    largest = max((len(group.get("members") or []) for group in groups), default=0)
    if largest == copies and copies:
        words = f"All {copies} copies are byte-identical."
    elif largest >= 2:
        words = (
            f"{largest} of {copies} copies are byte-identical; the others differ in their bytes."
        )
    else:
        words = "No two copies have the same bytes (their tags or audio data differ)."
    if stale:
        words += f" {stale} changed since the scan."
    if unavailable:
        words += f" {unavailable} could not be read."
    # 0.8.62 (T0994): the copies Duplicates leaves out are not checked.
    left_out = len(result.get("left_out_video_paths") or [])
    if left_out:
        words += f" {left_out} left out: a video track, or a track list that could not be read."
    return words


__all__ = [
    "CHOSEN_SENTENCE",
    "KEEP_ALSO",
    "KEEP_CHOSEN",
    "KEEP_RANKED",
    "REMOVAL_DESTINATION_LABELS",
    "REMOVE",
    "TRASH_LABEL",
    "CopyView",
    "GroupView",
    "byte_check_text",
    "copy_heading",
    "group_view",
    "list_entry",
    "megabytes",
    "plex_words",
    "quality_text",
    "ranking_reason",
    "removal_destination_summary",
    "removal_preview_refusal",
    "stars",
    "summary_text",
    "tags_text",
    "video_note_text",
    "video_tracks_left_out",
    "video_tracks_unknown",
]
