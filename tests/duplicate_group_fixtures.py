"""Made-up duplicate groups, decided by the real rules (0.9.10).

``audited`` returns the document ``library.duplicates.audit`` saves for one group, with its
ranking steps: the copies pass the same ranking, whole-album rules and choice of a person as in a
library. No database, no audio file: every measured fact is stated here.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, cast

from beatneat.application import duplicate_copies as copies_of
from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules

ROOT = "M:\\Music\\"
SETTINGS = copies_of.AuditSettings()


@dataclass(frozen=True)
class Copy:
    """One made-up copy; ``place`` is its path below the music folder, with "/"."""

    place: str
    kbps: float = 192
    title: str = "Afterglow"
    album: str = "Afterglow"
    artist: str = "Neon Atlas"
    album_artist: str | None = None
    track: int = 1
    reviewed: bool = True
    integrity: str = "pass"
    seconds: float = 214.0
    # What the audio measured; None: not analysed yet. An empty mapping: nothing unusual.
    measured: Mapping[str, Any] | None = field(default_factory=dict)
    header: Mapping[str, Any] = field(default_factory=dict)
    origin: aq.LossyOrigin | None = None
    fingerprint_ber: float | None = None
    size: int | None = None

    @property
    def path(self) -> str:
        if self.place[1:3] in {":\\", ":/"}:
            return self.place.replace("/", "\\")
        return ROOT + self.place.replace("/", "\\")

    @property
    def lossless(self) -> bool:
        return rules.lossless_suffix("." + self.place.rpartition(".")[2].casefold())


def _member(copy: Copy, settings: copies_of.AuditSettings, number: int) -> copies_of.Member:
    rate = int(copy.header.get("sample_rate", 44_100))
    row = copies_of.CopyRow(
        record_id=number,
        path=copy.path,
        size_bytes=copy.size or round(copy.kbps * 125 * copy.seconds),
        modified_time_ns=number,
        title=copy.title,
        artist=copy.artist,
        album=copy.album,
        album_artist=copy.album_artist or copy.artist,
        track_number=copy.track,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
        composer=None,
        producer=None,
        publisher=None,
        duration=copy.seconds,
        bitrate=round(copy.kbps * 1000) or None,
        sample_rate=rate,
        channels=int(copy.header.get("channels", 2)),
        integrity_state="pass",
        integrity_findings=None,
        review_state="",
    )
    lossless = copy.lossless and copy.origin is None
    suffix = row.suffix
    header = aq.HeaderFacts(
        **{
            "codec": rules.suffix_codec(copy.path, lossless=copy.lossless),
            "lossless": copy.lossless,
            "bitrate_kbps": copy.kbps or None,
            "bitrate_mode": None if copy.lossless else "cbr",
            "sample_rate": rate,
            "channels": 2,
            "bits_per_sample": 16 if copy.lossless else None,
            "md5_present": True if suffix == ".flac" else None,
            "duration_seconds": copy.seconds,
            **copy.header,
        }
    )
    decoded = None
    if copy.measured is not None:
        decoded = aq.DecodedFacts(
            **{
                "seconds": copy.seconds,
                "decoded_seconds": copy.seconds,
                "cutoff_hz": 21_000.0 if copy.lossless else aq.expected_mp3_lowpass(copy.kbps),
                "cutoff_sharpness_db": 12.0,
                "loudness_lufs": -11.0,
                "dynamic_range_db": 9.0,
                **copy.measured,
            }
        )
    rendered = f"{copy.track:02d} - {copy.title}{suffix}"
    return copies_of.Member(
        row,
        lossless=lossless,
        integrity=copy.integrity,
        tags=copies_of.TagInfo(
            status="written" if copy.reviewed else "none", reason="made_up_for_a_test"
        ),
        rendered_name=rendered,
        folder_fit=rules.folder_fit(
            copy.path,
            album=copy.album,
            artist=copy.artist,
            album_artist=copy.album_artist,
            rank_sync_backups_last=settings.rank_sync_backups_last,
        ),
        profile=aq.QualityProfile(
            header, decoded, status="header_only" if decoded is None else "analysed"
        ),
        quality=settings.quality,
        fingerprint_ber=copy.fingerprint_ber,
        origin=copy.origin,
    )


class _Auditor:
    """What the album rules and a person's choice need of the auditor."""

    def __init__(self, settings: copies_of.AuditSettings, not_removable: Sequence[str]) -> None:
        self.settings = settings
        self._not_removable = tuple(not_removable)

    def conclude(self, item: copies_of.GroupItem) -> None:
        item.not_removable = list(self._not_removable)
        if item.album_rule in {"whole_album", "album_vs_album"} and not item.removed:
            item.not_removable.append("whole_albums_partly_overlap")

    def _measure(self, member: copies_of.Member) -> None:
        member.integrity = "pass"


def whole_album(copy: Copy, tracks: int = 11) -> albums.AlbumUnit:
    """The complete album in the folder of ``copy``, which is one of its songs."""

    folder = copy.path.rpartition("\\")[0]
    paths = [
        copy.path if number == copy.track else f"{folder}\\{number:02d} - Song {number}.mp3"
        for number in range(1, tracks + 1)
    ]
    found = albums.whole_album_units(
        albums.AlbumTrack(
            path=path,
            album=copy.album,
            album_artist=copy.album_artist or copy.artist,
            artist=copy.artist,
            track_number=number,
            track_total=tracks,
        )
        for number, path in enumerate(paths, start=1)
    )
    return found[0]


def audited(
    copies: Sequence[Copy],
    *,
    settings: copies_of.AuditSettings = SETTINGS,
    choose: str | None = None,
    whole_albums: Sequence[albums.AlbumUnit] = (),
    not_removable: Sequence[str] = (),
    proof: str = "same_fingerprint",
) -> dict[str, Any]:
    """The saved comparison of one group. ``whole_albums``: complete albums of its copies, the
    best first; ``choose``: the place of the copy that a person keeps instead."""

    members = [_member(copy, settings, number) for number, copy in enumerate(copies, start=1)]
    ranked = rules.rank_copies(
        [member.facts() for member in members],
        order=settings.quality_order,
        priority=settings.location_priority,
        prefer_fitting_folders=settings.prefer_fitting_folders,
        per_format_class=settings.keep_per_format_class,
        quality=settings.quality,
    )
    by_path = {entry.facts.path: entry for entry in ranked}
    for member in members:
        member.ranked = by_path[member.row.path]
    members.sort(key=lambda member: cast(rules.RankedCopy, member.ranked).rank)
    item = copies_of.GroupItem(
        "copies",
        members,
        proof_kind=proof,
        kept_because=rules.kept_because(ranked),
        quality_model=settings.quality.model,
        album_rule="per_track" if settings.keep_whole_albums else None,
        not_removable=list(not_removable),
    )
    auditor = cast(copies_of.DuplicateCopiesAuditor, _Auditor(settings, not_removable))
    if whole_albums:
        _decide_albums(auditor, item, whole_albums)
    if choose is not None:
        copies_of.DuplicateCopiesAuditor.keep_chosen(auditor, item, Copy(choose).path)
    document = item.document(settings.location_priority)
    document["ranking"] = item.ranking_document(settings)
    return document


def _decide_albums(
    auditor: copies_of.DuplicateCopiesAuditor,
    item: copies_of.GroupItem,
    units: Sequence[albums.AlbumUnit],
) -> None:
    settings = auditor.settings
    unit_of = {albums.path_key(path): unit.unit_id for unit in units for path in unit.paths}
    lossless = {
        unit_of[key]: member.lossless
        for member in item.members
        if (key := albums.path_key(member.row.path)) in unit_of
    }
    order = tuple(unit.unit_id for unit in units)

    def rank_units(wanted: Sequence[str]) -> albums.AlbumRanking:
        mine = tuple(unit for unit in order if unit in wanted)
        return albums.AlbumRanking(
            order=mine,
            keys={unit: () for unit in mine},
            names=(),
            summaries={unit: {} for unit in mine},
            decide=lambda _winner, _other: "bitrate",
        )

    group = albums.CopyGroup(
        group_id=item.group_id,
        proof_kind=str(item.proof_kind),
        copies=tuple(
            albums.GroupCopy(
                path=member.row.path,
                rank=cast(rules.RankedCopy, member.ranked).rank,
                unit_id=unit_of.get(albums.path_key(member.row.path)),
                lossless=member.lossless,
            )
            for member in item.members
        ),
    )
    # The other songs of two complete albums are copies of each other as well.
    rest = [
        albums.CopyGroup(
            group_id=f"song-{number}",
            proof_kind="same_fingerprint",
            copies=tuple(
                albums.GroupCopy(path, place, unit.unit_id, lossless.get(unit.unit_id, False))
                for place, (unit, path) in enumerate(songs, start=1)
            ),
        )
        for number in range(1, 40)
        if len(
            songs := [
                (unit, path)
                for unit in units
                for path in unit.paths
                if unit.position(path) == (1, number)
                and albums.path_key(path)
                not in {albums.path_key(member.row.path) for member in item.members}
            ]
        )
        > 1
    ]
    decisions = albums.decide_albums(
        [group, *rest],
        {unit.unit_id: unit for unit in units},
        rank_units=rank_units,
        required_kinds=rules.REQUIRED_PROOF_KINDS[settings.required_proof],
        per_format_class=settings.keep_per_format_class,
        unit_lossless=lambda unit: lossless.get(unit, False),
    )
    copies_of.DuplicateCopiesAuditor.apply_album_decision(
        auditor, item, decisions, {unit.unit_id: unit for unit in units}
    )


# -- every case the panel "Why this copy is kept" has to explain -----------------------------------

_ALBUM = "Neon Atlas/Afterglow"
FLAC = Copy(f"{_ALBUM}/01 - Afterglow.flac", kbps=900)
STANDARD = Copy(f"{_ALBUM}/01 - Afterglow.mp3", kbps=128)
SAMPLER = Copy(
    "Various Artists/Summer Drive Hits/Neon Atlas - Afterglow.mp3",
    kbps=128,
    album="Summer Drive Hits",
    album_artist="Various Artists",
    track=4,
)
DOWNLOAD = Copy("Downloads/afterglow.mp3", kbps=64)
BACKUP = Copy("Backup/Afterglow/01 - Afterglow.mp3", kbps=192)
MOONS = Copy(
    "Neon Atlas/Paper Moons/03 - Paper Moons.mp3",
    kbps=320,
    title="Paper Moons",
    album="Paper Moons",
    track=3,
)
UNDERTOW = Copy(
    "Neon Atlas/Undertow/01 - Undertow.mp3", kbps=320, title="Undertow", album="Undertow"
)
FIRES = Copy(
    "Neon Atlas/Small Hours/05 - Signal Fires.mp3",
    kbps=256,
    title="Signal Fires",
    album="Small Hours",
    track=5,
)
SINGLE = replace(FIRES, place="Downloads/signal fires.mp3", kbps=128)
HELD = "Check this group in Review first. The copies may not be the same recording."


def _case_owner() -> dict[str, Any]:
    return audited([FLAC, STANDARD, SAMPLER, DOWNLOAD])


def _case_folder() -> dict[str, Any]:
    return audited([MOONS, replace(MOONS, place="Neon Atlas/Lanterns/03 - Paper Moons.mp3")])


def _case_chosen() -> dict[str, Any]:
    low = replace(UNDERTOW, place="Various Artists/Summer Drive Hits/07 - Undertow.mp3", kbps=192)
    return audited([low, UNDERTOW], choose=low.place)


def _case_album() -> dict[str, Any]:
    return audited([FIRES, SINGLE], whole_albums=[whole_album(FIRES)])


def _case_single() -> dict[str, Any]:
    better = replace(SINGLE, kbps=320)
    return audited([FIRES, better], whole_albums=[whole_album(FIRES)])


def _case_albums() -> dict[str, Any]:
    best = replace(STANDARD, kbps=320)
    return audited([best, BACKUP], whole_albums=[whole_album(best), whole_album(BACKUP)])


def _case_made_from() -> dict[str, Any]:
    made = replace(FLAC, origin=aq.LossyOrigin(codec="mp3", bitrate_kbps=128))
    return audited([replace(STANDARD, kbps=320), made])


def _case_repair() -> dict[str, Any]:
    best = replace(STANDARD, kbps=320, integrity="repairable")
    return audited([best, replace(DOWNLOAD, kbps=128)])


def _case_transcode() -> dict[str, Any]:
    fake = replace(
        DOWNLOAD, kbps=320, measured={"cutoff_hz": 16_000.0, "cutoff_sharpness_db": 45.0}
    )
    return audited([replace(STANDARD, kbps=256), fake])


def _case_not_analysed() -> dict[str, Any]:
    return audited([replace(STANDARD, measured=None), replace(SAMPLER, measured=None)])


def _case_same_reason() -> dict[str, Any]:
    copies = [replace(DOWNLOAD, place=f"Downloads/afterglow ({n}).mp3") for n in (1, 2, 3)]
    return audited([STANDARD, *copies])


def _case_thirty() -> dict[str, Any]:
    rates = (320, 256, 192, 128, 64)
    copies = [
        replace(STANDARD, place=f"{_ALBUM} {n // 3}/{n:02d} - Afterglow.mp3", kbps=rates[n % 5])
        for n in range(1, 30)
    ]
    return audited([FLAC, *copies])


def _case_blocked() -> dict[str, Any]:
    return audited([STANDARD, DOWNLOAD], not_removable=("needs_review",))


def _case_long_names() -> dict[str, Any]:
    folder = "Greatest Summer Drive Hits of the Long Warm Evenings Volume 12"
    name = "Neon_Atlas_and_the_Paper_Moon_Orchestra-Afterglow_(Extended_Midnight_Version).mp3"
    return audited([STANDARD, replace(SAMPLER, place=f"Various Artists/{folder}/{name}")])


CASES: Mapping[str, Callable[[], dict[str, Any]]] = {
    "owner": _case_owner,
    "folder": _case_folder,
    "chosen": _case_chosen,
    "album": _case_album,
    "single": _case_single,
    "albums": _case_albums,
    "made_from": _case_made_from,
    "repair": _case_repair,
    "transcode": _case_transcode,
    "not_analysed": _case_not_analysed,
    "same_reason": _case_same_reason,
    "thirty": _case_thirty,
    "blocked": _case_blocked,
    "long_names": _case_long_names,
}


# -- many made-up groups ----------------------------------------------------------------------

_FOLDERS = (
    "Neon Atlas/{album}",
    "Neon Atlas/Lanterns",
    "Various Artists/Summer Drive Hits",
    "Downloads",
    "Phone/F07",
    "Unsorted/Mixed",
    ".stversions/Neon Atlas/{album}",
)
_NAMES = (
    "{track:02d} - {title}",
    "Neon Atlas - {title}",
    "{title}",
    "{title} (2)",
    "{title}-Copy(1)",
)
_TITLES = ("Afterglow", "Paper Moons", "Undertow", "Signal Fires", "Glass Harbour")


def made_up_group(seed: int) -> dict[str, Any]:
    """One of any number of groups, always the same for a ``seed``."""

    pick = random.Random(seed)
    title = pick.choice(_TITLES)
    album = pick.choice((title, "Small Hours", "Lanterns"))
    track = pick.randint(1, 11)
    copies: list[Copy] = []
    places: set[str] = set()
    for _ in range(pick.choice((2, 2, 2, 3, 3, 4, 6, 9, 30))):
        suffix = pick.choice(("mp3", "mp3", "mp3", "flac", "m4a", "ogg", "wma"))
        folder = pick.choice(_FOLDERS).format(album=album)
        name = pick.choice(_NAMES).format(track=track, title=title)
        while (place := f"{folder}/{name}.{suffix}") in places:
            folder += "/Again"
        places.add(place)
        lossless = suffix == "flac"
        header: dict[str, Any] = {}
        measured: dict[str, Any] | None = {}
        if lossless and pick.random() < 0.3:
            header = {"bits_per_sample": 24, "sample_rate": pick.choice((44_100, 96_000))}
        if not lossless and pick.random() < 0.3:
            header = {"bitrate_mode": "vbr", "encoder": "LAME3.100", "encoder_settings": "-V0"}
        if pick.random() < 0.2:
            measured = None
        elif pick.random() < 0.35:
            measured = pick.choice(
                (
                    {"decode_errors": 40},
                    {"dropouts": 3},
                    {"silent_gaps": 1},
                    {"cutoff_hz": 16_000.0, "cutoff_sharpness_db": 45.0},
                    {"decoded_seconds": 180.0},
                    {"clipped_runs": 900},
                    {"dynamic_range_db": 4.0},
                    {"loudness_lufs": -28.0},
                    {"dc_offset": 0.2},
                )
            )
        origin = None
        if lossless and pick.random() < 0.2:
            origin = aq.LossyOrigin(codec="mp3", bitrate_kbps=pick.choice((128, 320)))
        copies.append(
            Copy(
                place,
                kbps=pick.choice((880, 950)) if lossless else pick.choice((64, 128, 192, 256, 320)),
                title=title,
                album=album if pick.random() < 0.85 else "Summer Drive Hits",
                track=track,
                reviewed=pick.random() < 0.6,
                integrity=pick.choice(("pass",) * 8 + ("repairable", "fail", "damaged")),
                seconds=pick.choice((214.0, 214.0, 214.0, 206.0)),
                measured=measured,
                header=header,
                origin=origin,
                fingerprint_ber=pick.choice((0.0, 0.01, 0.09)),
            )
        )
    settings = SETTINGS
    if pick.random() < 0.3:
        settings = replace(settings, keep_per_format_class=False)
    if pick.random() < 0.25:
        settings = replace(settings, quality=replace(settings.quality, model="basic"))
    if pick.random() < 0.3:
        settings = replace(
            settings, location_priority=(ROOT + "Neon Atlas", rules.OTHER_FOLDERS, ROOT + "Phone")
        )
    units: list[albums.AlbumUnit] = []
    choose = None
    if pick.random() < 0.25:
        for copy in copies:
            unit = whole_album(copy)
            if len(units) < 2 and unit.folder not in {each.folder for each in units}:
                units.append(unit)
    elif pick.random() < 0.25:
        choose = pick.choice(copies).place
    return audited(copies, settings=settings, choose=choose, whole_albums=units)
