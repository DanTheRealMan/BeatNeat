"""Duplicate copies: whole albums are kept together (0.7.66).

The whole-album rule: duplicate removal keeps whole albums together. When a single loose track
has better characteristics than the same track inside a whole album, both are kept. Of two or more
entire albums, the album with the best characteristics is kept.

The 0.7.61-0.7.63 rule kept each track's best copy. An audit of removed copies found removals
that broke whole albums: some lost a track to a better loose track, most to a copy in another
whole copy of the same album, where per-track picks split both copies ("Rush - A Farewell To
Kings": tracks 1, 2, 3, 5 and 6 removed from one copy, track 4 from the other).

This module holds the pure rules (no I/O):

* **Album units** (:func:`whole_album_units`): the audio files directly in one folder that share
  an album tag (the folded album and album artist, falling back to the artist) form a *whole
  album* when they hold every track 1..N of each disc present (N is the highest track total the
  disc's files carry, else its highest track number) and N summed over the discs is at least the
  minimum (setting ``duplicate_copies_whole_album_min_tracks``). Two files at one position (a
  "-Copy(1)") are one track. Every other file is a *loose copy*.
* **Album ranking** (:func:`rank_albums`): the lossless share, the mean effective bit rate (the
  setting ``duplicate_copies_quality_order`` may put the integrity first), the integrity (the
  worst verdict, then the share passing), the location priority, the folder fit, the share of
  reviewed tags, the share of standard names (the mean name standardness), the shorter folder
  path. Each position counts with its best copy.
* **Decisions** (:func:`decide_albums`): rule 1 (a copy in a whole album is never removed for a
  loose copy; a better loose copy is kept too), rule 2 (of whole albums linked by duplicate groups
  the best is kept whole; another is removed whole only when every one of its files has a copy in
  the kept album proven by the required proof, else both are kept: ``album_overlap_kept``), and
  within a kept album same-folder copies follow the per-track rule.
* **Format classes** (0.7.85, the format-class rule, setting
  ``duplicate_copies_keep_per_format_class``): with ``per_format_class`` the best lossless album
  and the best lossy album of a cluster are both kept whole (an album's class is the class of
  most of its tracks), a losing album is removed whole only for a kept album of its own class,
  and in a group the best copy of each format class is kept: the kept albums' copies, a better
  loose copy of a class the kept albums have, or the best copy of a class no kept album has.
  Every removed copy is removed in favour of the kept copy of its own class.
"""

from __future__ import annotations

import hashlib
import ntpath
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import pairwise
from pathlib import PureWindowsPath
from typing import Any, Final, Literal

from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_copies as rules
from beatneat.domain.lossy_origin import cutoffs_decide

DEFAULT_MIN_TRACKS: Final = 4
MIN_TRACKS_RANGE: Final = (2, 99)


# 0.8.12: a page's comparison asked about a million times for some ten thousand paths;
# both keys keep their recent answers (pure functions of the path, bounded).
@lru_cache(maxsize=rules.KEY_MEMORY)
def path_key(path: str) -> str:
    """Use Windows filename equality. Unicode text folding can merge two distinct files."""

    return ntpath.normcase(PureWindowsPath(path))


@lru_cache(maxsize=rules.KEY_MEMORY)
def folder_key(path: str) -> str:
    return str(PureWindowsPath(path).parent).casefold()


# -- album units -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AlbumTrack:
    """What deciding album units needs of one file."""

    path: str
    album: str | None
    album_artist: str | None
    artist: str | None
    track_number: int | None
    track_total: int | None = None
    disc_number: int | None = None
    disc_total: int | None = None
    # 0.8.12: ``folder_key(path)`` when the caller has it already (not part of the identity).
    folder: str | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class AlbumUnit:
    """A whole album in one folder: every track 1..N of each disc present."""

    unit_id: str
    folder: str
    album: str
    album_artist: str
    # (disc, N) for each disc present, in disc order.
    discs: tuple[tuple[int, int], ...]
    # Every member file (as given) and its (disc, track) position.
    paths: tuple[str, ...]
    positions: Mapping[str, tuple[int, int]] = field(compare=False)

    @property
    def track_count(self) -> int:
        """The album's tracks (distinct positions; a second copy of a track does not count)."""

        return len(set(self.positions.values()))

    def position(self, path: str) -> tuple[int, int] | None:
        return self.positions.get(path_key(path))

    def label(self) -> str:
        return f'"{self.album}" ({self.album_artist}, {self.track_count} tracks)'

    def document(self) -> dict[str, Any]:
        return {
            "unit_id": self.unit_id,
            "folder": self.folder,
            "album": self.album,
            "album_artist": self.album_artist,
            "discs": [{"disc": disc, "tracks": tracks} for disc, tracks in self.discs],
            "track_count": self.track_count,
            "files": len(self.paths),
            "whole": True,
        }


def album_unit_key(track: AlbumTrack) -> tuple[str, str] | None:
    """The folded album and album artist (falling back to the artist) one file shares with the
    other files of its album (``None``: no album tag)."""

    album = rules.title_key(track.album)
    if not album:
        return None
    return album, rules.artist_key(track.album_artist or track.artist)


def unit_id(folder: str, key: tuple[str, str]) -> str:
    joined = "\n".join((folder.casefold(), *key))
    return "alb-" + hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def _most_common(values: Iterable[str | None]) -> str:
    counted = Counter(value for value in values if value)
    if not counted:
        return ""
    best = max(counted.values())
    return min(value for value, count in counted.items() if count == best)


def whole_album_units(
    tracks: Iterable[AlbumTrack],
    *,
    min_tracks: int = DEFAULT_MIN_TRACKS,
    pause: Callable[[], None] | None = None,
) -> list[AlbumUnit]:
    """The whole albums among ``tracks`` (any folders; each folder judged on its own files).

    A whole album: the files directly in one folder that share an album tag hold every track
    1..N of each disc present (N: the highest track total of the disc's files, else its highest
    track number), and the album has at least ``min_tracks`` tracks. A file without a track
    number is no member; two files at one position are one track; tracks above N are members.

    ``pause`` (0.8.64): called before each track and each album looked at (a comparison of the
    whole library pauses there for a busy window); it changes nothing found.
    """

    low, high = MIN_TRACKS_RANGE
    if not low <= min_tracks <= high:
        raise ValueError(f"A whole album has at least {low}-{high} tracks.")
    grouped: dict[tuple[str, tuple[str, str]], list[AlbumTrack]] = defaultdict(list)
    shown_folder: dict[str, str] = {}
    for track in tracks:
        if pause is not None:
            pause()
        key = album_unit_key(track)
        if key is None:
            continue
        folder = track.folder if track.folder is not None else folder_key(track.path)
        if folder not in shown_folder:
            # The folder's first file names it (0.8.12: worked out once per folder).
            shown_folder[folder] = rules.display_folder(track.path)
        grouped[(folder, key)].append(track)
    units: list[AlbumUnit] = []
    for (folder, key), members in sorted(grouped.items()):
        if pause is not None:
            pause()
        positions: dict[str, tuple[int, int]] = {}
        paths: list[str] = []
        by_disc: dict[int, set[int]] = defaultdict(set)
        totals: dict[int, int] = defaultdict(int)
        for track in sorted(members, key=lambda item: path_key(item.path)):
            number = track.track_number
            if number is None or number < 1:
                continue
            disc = track.disc_number if track.disc_number and track.disc_number > 0 else 1
            by_disc[disc].add(number)
            if track.track_total and track.track_total > 0:
                totals[disc] = max(totals[disc], track.track_total)
            positions[path_key(track.path)] = (disc, number)
            paths.append(track.path)
        if not by_disc:
            continue
        discs: list[tuple[int, int]] = []
        whole = True
        for disc in sorted(by_disc):
            numbers = by_disc[disc]
            last = totals[disc] or max(numbers)
            if not set(range(1, last + 1)) <= numbers:
                whole = False
                break
            discs.append((disc, last))
        if not whole or sum(tracks for _disc, tracks in discs) < min_tracks:
            continue
        units.append(
            AlbumUnit(
                unit_id=unit_id(folder, key),
                folder=shown_folder[folder],
                album=_most_common(track.album for track in members),
                album_artist=_most_common(track.album_artist or track.artist for track in members),
                discs=tuple(discs),
                paths=tuple(paths),
                positions=positions,
            )
        )
    return units


# -- album ranking -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AlbumFacts:
    """One whole album's copies as ranking sees them: the best copy of each position."""

    unit: AlbumUnit
    copies: tuple[rules.CopyFacts, ...]


ALBUM_CRITERIA_LABELS: Final[Mapping[str, str]] = {
    "lossless_share": "a larger share of lossless tracks",
    "bitrate": "a higher mean effective bit rate",
    "integrity": "fewer tracks with faults",
    "origin": "a larger share of original files, not ones made from other files",
    "location": "the preferred location",
    "folder_fit": "a folder that fits its tags",
    "tags": "a larger share of reviewed tags",
    "standard_name": "more standard file names",
    "reach": "audio that reaches a higher frequency",
    "path": "the shorter folder path (last tie-break)",
}


def album_criteria(
    order: rules.QualityOrder, *, prefer_fitting_folders: bool = True
) -> tuple[str, ...]:
    quality = (
        ("lossless_share", "bitrate", "integrity")
        if order == "lossless_bitrate_integrity"
        else ("lossless_share", "integrity", "bitrate")
    )
    fit = ("folder_fit",) if prefer_fitting_folders else ()
    return (*quality, "location", *fit, "tags", "standard_name", "path")


def _made_from_others(albums: Sequence[AlbumFacts]) -> frozenset[str]:
    """The whole albums made from another album compared here: no real lossless track (0.9.11:
    one whose sound was changed is none), and most of their tracks have their own source in it.
    Such an album never beats its source."""

    everywhere = {copy.path: album.unit.unit_id for album in albums for copy in album.copies}

    def from_another(album: AlbumFacts, copy: rules.CopyFacts) -> bool:
        return any(
            everywhere.get(source, album.unit.unit_id) != album.unit.unit_id
            for source in aq.made_of(copy)
        )

    return frozenset(
        album.unit.unit_id
        for album in albums
        if album.copies
        and not any(copy.lossless and own_sound(copy) for copy in album.copies)
        and sum(1 for copy in album.copies if from_another(album, copy)) * 2 > len(album.copies)
    )


def own_sound(copy: rules.CopyFacts) -> bool:
    """0.9.11: whether the Sound workshop left the sound of a copy as it was."""

    return copy.sound is None or not copy.sound.changed


def _own_sound_share(copies: Sequence[rules.CopyFacts]) -> float:
    return _share(sum(map(own_sound, copies)), len(copies))


def _original_share(copies: Sequence[rules.CopyFacts]) -> float:
    return _share(sum(1 for copy in copies if copy.origin is None), len(copies))


def _counted(albums: Sequence[AlbumFacts]) -> list[AlbumFacts]:
    """Each album with its copies as every ranking counts them (``duplicate_copies.ranked_as``)."""

    return [
        replace(album, copies=tuple(rules.ranked_as(copy) for copy in album.copies))
        for album in albums
    ]


def best_copies(
    unit: AlbumUnit,
    facts: Mapping[str, rules.CopyFacts],
    *,
    order: rules.QualityOrder = "lossless_bitrate_integrity",
    priority: Sequence[str] = rules.DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
    quality: aq.QualitySettings | None = None,
) -> tuple[rules.CopyFacts, ...]:
    """The best copy of each of the album's positions (by the per-track key; 0.7.88 part B: by
    the detailed model when ``quality`` is detailed), in position order; positions without facts
    are left out."""

    by_position: dict[tuple[int, int], list[rules.CopyFacts]] = defaultdict(list)
    for path in unit.paths:
        found = facts.get(path_key(path))
        position = unit.position(path)
        if found is not None and position is not None:
            by_position[position].append(rules.ranked_as(found))
    chosen: list[rules.CopyFacts] = []
    for position in sorted(by_position):
        if quality is not None and quality.detailed:
            members = by_position[position]
            chosen.append(
                members[0]
                if len(members) == 1
                else rules.detailed_best(
                    members,
                    quality=quality,
                    priority=priority,
                    prefer_fitting_folders=prefer_fitting_folders,
                )
            )
            continue
        chosen.append(
            max(
                by_position[position],
                key=lambda item: rules.copy_sort_key(
                    item,
                    order=order,
                    priority=priority,
                    prefer_fitting_folders=prefer_fitting_folders,
                ),
            )
        )
    return tuple(chosen)


def _share(count: int, total: int) -> float:
    return 0.0 if total <= 0 else round(count / total, 4)


def album_summary(album: AlbumFacts, priority: Sequence[str]) -> dict[str, Any]:
    """The album-level characteristics, as numbers and words."""

    copies = album.copies
    total = len(copies)
    lossy = [copy.bitrate_kbps for copy in copies if not copy.lossless]
    verdicts = [
        rules.INTEGRITY_ORDER.get(copy.integrity, rules.INTEGRITY_ORDER["not_checked"])
        for copy in copies
    ]
    worst = min(verdicts) if verdicts else rules.INTEGRITY_ORDER["not_checked"]
    worst_name = next(
        (
            copy.integrity
            for copy, verdict in zip(copies, verdicts, strict=True)
            if verdict == worst
        ),
        "not_checked",
    )
    fits = [copy.folder_fit for copy in copies if copy.folder_fit is not None]
    fit = min(fits, key=lambda item: item.rank) if fits else None
    location = rules.location_rank(album.unit.paths[0], priority) if album.unit.paths else None
    return {
        "tracks_ranked": total,
        "lossless_share": _share(sum(1 for copy in copies if copy.lossless), total),
        "mean_bitrate_kbps": round(sum(lossy) / len(lossy), 1) if lossy else None,
        "worst_integrity": worst_name,
        "integrity_passing_share": _share(
            sum(1 for verdict in verdicts if verdict >= rules.INTEGRITY_ORDER["pass"]), total
        ),
        "location": None if location is None else location[1],
        "folder_fit": None if fit is None else fit.code,
        "reviewed_tags_share": _share(
            sum(1 for copy in copies if rules.TAG_STATUS_ORDER.get(copy.tag_status, 0)), total
        ),
        "standard_name_mean": round(sum(copy.standard_name for copy in copies) / total, 4)
        if total
        else 0.0,
    }


def _album_value(album: AlbumFacts, criterion: str, priority: Sequence[str]) -> object:
    copies = album.copies
    total = len(copies)
    if criterion == "lossless_share":
        return _share(sum(1 for copy in copies if copy.lossless), total)
    if criterion == "bitrate":
        lossy = [copy.bitrate_kbps for copy in copies if not copy.lossless]
        return round(sum(lossy) / len(lossy), 1) if lossy else 0.0
    if criterion == "integrity":
        verdicts = [
            rules.INTEGRITY_ORDER.get(copy.integrity, rules.INTEGRITY_ORDER["not_checked"])
            for copy in copies
        ]
        if not verdicts:
            return (rules.INTEGRITY_ORDER["not_checked"], 0.0)
        passing = sum(1 for verdict in verdicts if verdict >= rules.INTEGRITY_ORDER["pass"])
        return (min(verdicts), _share(passing, total))
    if criterion == "location":
        return -rules.location_rank(album.unit.paths[0], priority)[0] if album.unit.paths else 0
    if criterion == "folder_fit":
        ranks = [
            rules.FOLDER_FIT_RANK["neutral"] if copy.folder_fit is None else copy.folder_fit.rank
            for copy in copies
        ]
        return min(ranks) if ranks else rules.FOLDER_FIT_RANK["neutral"]
    if criterion == "tags":
        return _share(
            sum(1 for copy in copies if rules.TAG_STATUS_ORDER.get(copy.tag_status, 0)), total
        )
    if criterion == "standard_name":
        return round(sum(copy.standard_name for copy in copies) / total, 4) if total else 0.0
    # 0.9.10: two albums of one folder never tie here, so the order they come in decides nothing.
    folder = album.unit.folder
    return (
        -len(folder),
        tuple(-ord(character) for character in folder.casefold()),
        album.unit.unit_id,
    )


@dataclass(frozen=True, slots=True)
class AlbumRanking:
    """Whole albums best first, and which criterion separates any two of them."""

    order: tuple[str, ...]
    keys: Mapping[str, tuple[object, ...]]
    names: tuple[str, ...]
    summaries: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    # 0.7.88 part B (the detailed model): the stage at which the second album loses to the first
    # when only the two compete (the keys are then not compared).
    decide: Callable[[str, str], str] | None = field(default=None, compare=False)

    def deciding(self, winner: str, other: str) -> str:
        if self.decide is not None:
            return self.decide(winner, other)
        for name, mine, theirs in zip(self.names, self.keys[winner], self.keys[other], strict=True):
            if mine != theirs:
                return aq.factor_of(name)
        return "path"

    def rank(self, unit: str) -> int:
        return self.order.index(unit) + 1


def rank_albums(
    albums: Sequence[AlbumFacts],
    *,
    order: rules.QualityOrder = "lossless_bitrate_integrity",
    priority: Sequence[str] = rules.DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
    quality: aq.QualitySettings | None = None,
) -> AlbumRanking:
    """Rank whole albums by their album-level characteristics (best first); 0.7.88 part B: by
    the detailed model's album stages when ``quality`` is detailed."""

    if quality is not None and quality.detailed:
        return rank_albums_detailed(
            albums,
            quality=quality,
            priority=priority,
            prefer_fitting_folders=prefer_fitting_folders,
        )
    albums = _counted(albums)
    names = album_criteria(order, prefer_fitting_folders=prefer_fitting_folders)
    made = _made_from_others(albums)
    copies = [copy for album in albums for copy in album.copies]
    lossy = any(copy.origin is not None for copy in copies)
    changed = not all(map(own_sound, copies))
    if lossy or changed:
        first, sound, last = rules.ORIGIN_STEPS
        names = (
            first,
            names[0],
            *((sound,) if changed else ()),
            *names[1:3],
            *((last,) if lossy else ()),
            *names[3:],
        )

    def value(album: AlbumFacts, name: str) -> object:
        if name == "origin.source":
            return 0 if album.unit.unit_id in made else 1
        if name == "origin.sound":
            return _own_sound_share(album.copies)
        if name == "origin.original":
            return _original_share(album.copies)
        return _album_value(album, name, priority)

    keys = {album.unit.unit_id: tuple(value(album, name) for name in names) for album in albums}
    views = _album_views(albums)

    # Keep the basic keys as tie-breaks within the usual album margin.
    def stage(name: str, index: int) -> aq.Stage:
        return aq.Stage(name, lambda view: keys[view.key][index])

    stages = [
        _playback_stage(),
        *(stage(name, index) for index, name in enumerate(names)),
        aq.Stage("path", lambda view: view.key),
    ]
    ordered, decide = _order_albums(views, stages)
    return AlbumRanking(
        order=tuple(view.key for view in ordered),
        keys=keys,
        names=names,
        summaries={album.unit.unit_id: album_summary(album, priority) for album in albums},
        decide=decide,
    )


def album_criterion_label(criterion: str | None) -> str:
    name = criterion or ""
    if name in ALBUM_CRITERIA_LABELS:
        return ALBUM_CRITERIA_LABELS[name]
    if name in _ALBUM_STAGE_LABELS:
        return _ALBUM_STAGE_LABELS[name]
    return aq.stage_label(name) or name


# -- the detailed model's album stages (0.7.88 part B) ---------------------------------------------

# A flaw counted per album (damaged tracks, tracks with decoder errors, incomplete, transcoded or
# clipped tracks) decides between two whole albums only when the shares of tracks without it
# differ by more than this: one damaged track of ten never sends a better album away (its group
# is refused instead and both albums stay whole, the 0.7.66 rule).
ALBUM_SHARE_BAND: Final = 0.25
_ALBUM_STAGE_LABELS: Final[Mapping[str, str]] = {
    "drm": "fewer DRM-protected tracks",
    "lossless_share": "a larger share of lossless tracks",
    "integrity": "a larger share of intact tracks (no integrity failure, no decoder error)",
    "completeness": "a larger share of complete tracks (no missing audio, dropouts or gaps)",
    "authenticity": "a larger share of lossless tracks without transcode signs",
    "resolution": "a higher real resolution (bit depth, sample rate)",
    "origin": "a larger share of original files, not ones made from other files",
    "encoding": "a larger share of VBR tracks and better encoders",
    "level": "a better audio level (loudness, fewer clipped tracks, more dynamic range)",
    "level.clipping": "a larger share of tracks without clipping",
}


@dataclass(frozen=True, slots=True)
class _AlbumView:
    facts: AlbumFacts
    tracks: tuple[aq.CopyQuality, ...]

    @property
    def key(self) -> str:
        return self.facts.unit.unit_id

    @property
    def analysed(self) -> bool:
        return all(track.analysed for track in self.tracks)


def _album_views(albums: Sequence[AlbumFacts]) -> list[_AlbumView]:
    return [
        _AlbumView(album, tuple(rules.quality_view(copy) for copy in album.copies))
        for album in albums
    ]


def _playback_stage() -> aq.Stage:
    """Prefer albums with less damaged sound, within the album rule."""

    def sound(view: _AlbumView) -> float | None:
        if not view.analysed:
            return None
        return _share(sum(not aq.damage_known(track) for track in view.tracks), len(view.tracks))

    return aq.Stage("integrity.playback", sound, absolute=ALBUM_SHARE_BAND)


def _order_albums(
    views: Sequence[_AlbumView], stages: Sequence[aq.Stage]
) -> tuple[list[_AlbumView], Callable[[str, str], str]]:
    def key(view: _AlbumView) -> str:
        return view.key

    ordered, _losses = aq.full_order(views, stages, key=key)
    by_key = {view.key: view for view in views}

    def decide(winner: str, other: str) -> str:
        loss = aq.pairwise(by_key[winner], by_key[other], stages, key=key)
        return "path" if loss is None else aq.factor_of(loss.stage)

    return ordered, decide


def _mean(values: Sequence[float]) -> float | None:
    return None if not values else round(sum(values) / len(values), 2)


def _album_tie_stage(name: str, priority: Sequence[str]) -> aq.Stage:
    def value(view: _AlbumView) -> object:
        return _album_value(view.facts, name, priority)

    return aq.Stage(name, value)


def rank_albums_detailed(
    albums: Sequence[AlbumFacts],
    *,
    quality: aq.QualitySettings,
    priority: Sequence[str] = rules.DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
) -> AlbumRanking:
    """Whole albums ranked by the detailed model, the track profiles aggregated per album.

    The stages follow ``duplicate_copies_quality_factors``: DRM and the lossless share first,
    then per factor the album's worst integrity verdict and decoder errors, its tracks with
    missing audio or dropouts, its transcoded lossless tracks, its mean real resolution, its
    mean effective (MP3-equivalent) bit rate within the bit rate tie band, its share of VBR
    tracks and its encoders, its loudness against the other albums, its clipped tracks and its
    mean dynamic range within the margin; then the location, folder fit, reviewed tags, standard
    names, how high its lossless tracks reach on average and the shorter folder path. A decoded
    measurement counts for an album all of whose tracks have one (0.9.10: whether or not the
    other albums do; an album without it is neither better nor worse there).
    """

    albums = _counted(albums)
    made = _made_from_others(albums)
    views = _album_views(albums)
    sensitivity = quality.transcode_sensitivity
    band = quality.bitrate_band_percent / 100.0

    def transcoded(track: aq.CopyQuality) -> aq.Transcode | None:
        return aq.transcode_assessment(track.header, track.decoded, sensitivity)

    def drm(view: _AlbumView) -> int:
        return -sum(1 for track in view.tracks if track.header.drm)

    def lossless_share(view: _AlbumView) -> float:
        return _share(sum(1 for track in view.tracks if track.header.lossless), len(view.tracks))

    def share_without(view: _AlbumView, flaw: Callable[[aq.CopyQuality], bool]) -> float:
        return _share(sum(1 for track in view.tracks if not flaw(track)), len(view.tracks))

    def verdict(view: _AlbumView) -> float:
        return share_without(view, lambda track: track.integrity in {"damaged", "fail"})

    def unrepaired(view: _AlbumView) -> float:
        return share_without(view, lambda track: track.integrity == "repairable")

    def incomplete(view: _AlbumView) -> float | None:
        if not view.analysed:
            return None
        return share_without(
            view,
            lambda track: (
                track.decoded is not None
                and bool(
                    aq.missing_seconds(track.decoded, track.duration) > aq.TRUNCATED_SECONDS
                    or track.decoded.dropouts
                    or track.decoded.silent_gaps
                )
            ),
        )

    # How high each song of the album reaches in the album that holds the most of it.
    at_position: dict[tuple[int, int] | None, list[aq.CopyQuality]] = defaultdict(list)
    for view in views:
        for track in view.tracks:
            at_position[view.facts.unit.position(track.key)].append(track)
    widest = {position: aq.widest_cutoff(tracks) for position, tracks in at_position.items()}

    def authentic(view: _AlbumView) -> float | None:
        if not any(track.header.lossless for track in view.tracks):
            return 1.0
        if not view.analysed:
            return None
        return share_without(
            view,
            lambda track: (
                track.header.lossless
                and aq.ends_early(transcoded(track), widest[view.facts.unit.position(track.key)])
            ),
        )

    def reach(view: _AlbumView) -> float | None:
        ends = [rules.audio_reach(track) for track in view.tracks if track.header.lossless]
        measured = [end for end in ends if end is not None]
        return _mean(measured) or 0.0 if len(measured) == len(ends) else None

    def depth(view: _AlbumView) -> float | None:
        values: list[float] = []
        for track in view.tracks:
            if not track.header.lossless:
                continue
            bits = aq.effective_bits(track.header, track.decoded)
            rate = aq.effective_sample_rate(track.header, track.decoded)
            if bits is None or rate is None:
                return None
            values.append(float(bits * rate))
        return _mean(values) or 0.0

    def padded(view: _AlbumView) -> float:
        return share_without(
            view,
            lambda track: (
                track.header.lossless
                and track.decoded is not None
                and aq.stores_padding(track.header, track.decoded)
            ),
        )

    def rate_class(view: _AlbumView) -> int | None:
        classes: list[int] = []
        for track in view.tracks:
            if track.header.lossless:
                continue
            rate = track.header.sample_rate
            if rate is None:
                return None
            classes.append(2 if rate >= 44_100 else 1 if rate >= 32_000 else 0)
        return min(classes, default=2)

    def lossy_rate(view: _AlbumView) -> float | None:
        values: list[float] = []
        for track in view.tracks:
            if track.header.lossless:
                continue
            value = aq.equivalent_kbps(track.header, quality, transcoded(track))
            if value is None:
                return None
            values.append(value)
        return _mean(values) or 0.0

    def vbr(view: _AlbumView) -> float | None:
        lossy = [track for track in view.tracks if not track.header.lossless]
        if not lossy or quality.vbr_preference == "off":
            return 0.0
        if any(track.profile is None for track in lossy):
            return None
        return round(
            sum(1 for track in lossy if track.header.bitrate_mode in {"vbr", "abr"}) / len(lossy),
            2,
        )

    def encoders(view: _AlbumView) -> float | None:
        if any(track.profile is None for track in view.tracks):
            return None
        return _mean([float(aq.encoder_tier(track.header)) for track in view.tracks])

    loudness_of = {
        view.key: _mean(
            [
                track.decoded.loudness_lufs
                for track in view.tracks
                if track.decoded is not None and track.decoded.loudness_lufs is not None
            ]
        )
        for view in views
    }
    known_loudness = [value for value in loudness_of.values() if value is not None]
    middle = sorted(known_loudness)[len(known_loudness) // 2] if known_loudness else None

    def quiet(view: _AlbumView) -> int | None:
        value = loudness_of[view.key]
        if not view.analysed or value is None or middle is None:
            return None
        return 0 if value < middle - quality.quiet_margin_lu else 1

    def clipped(view: _AlbumView) -> float | None:
        if not view.analysed:
            return None
        return share_without(
            view,
            lambda track: (
                track.decoded is not None
                and track.decoded.clipped_runs_per_minute >= quality.clipping_runs_per_minute
            ),
        )

    def dynamic(view: _AlbumView) -> float | None:
        if not view.analysed:
            return None
        values = [
            track.decoded.dynamic_range_db
            for track in view.tracks
            if track.decoded is not None and track.decoded.dynamic_range_db is not None
        ]
        return _mean(values)

    factor_stages: dict[str, list[aq.Stage]] = {
        "integrity": [
            aq.Stage("integrity.verdict", verdict, absolute=ALBUM_SHARE_BAND),
        ],
        "completeness": [aq.Stage("completeness", incomplete, absolute=ALBUM_SHARE_BAND)],
        "authenticity": [aq.Stage("authenticity", authentic, absolute=ALBUM_SHARE_BAND)],
        "resolution": [
            aq.Stage("resolution.depth", depth),
            aq.Stage("resolution.padding", padded, absolute=ALBUM_SHARE_BAND),
            aq.Stage("resolution.sample_rate", rate_class),
        ],
        "bitrate": [aq.Stage("bitrate.lossy", lossy_rate, band=band)],
        "encoding": [aq.Stage("encoding.vbr", vbr), aq.Stage("encoding.encoder", encoders)],
        "level": [
            aq.Stage("level.quiet", quiet),
            aq.Stage("level.clipping", clipped, absolute=ALBUM_SHARE_BAND),
            aq.Stage("level.dynamic_range", dynamic, absolute=quality.dynamic_range_margin_db),
        ],
        "fingerprint": [],
    }
    tie_names = ["location", *(["folder_fit"] if prefer_fitting_folders else [])]
    tie_names += ["tags", "standard_name"]
    stages: list[aq.Stage] = [
        aq.Stage("drm", drm),
        _playback_stage(),
        aq.Stage("lossless_share", lossless_share),
    ]
    if made:
        stages.append(aq.Stage("origin.source", lambda view: 0 if view.key in made else 1))
    if not all(own_sound(copy) for view in views for copy in view.facts.copies):
        stages.append(
            aq.Stage(
                "origin.sound",
                lambda view: _own_sound_share(view.facts.copies),
                absolute=ALBUM_SHARE_BAND,
            )
        )
    original = aq.Stage(
        "origin.original",
        lambda view: _original_share(view.facts.copies),
        absolute=ALBUM_SHARE_BAND,
    )
    for factor in quality.factors:
        stages.extend(factor_stages.get(factor, ()))
        if factor == "bitrate":
            stages.append(original)
    if "bitrate" not in quality.factors:
        stages.append(original)
    # A repair fixes these without touching the sound, so they decide only between equal albums.
    stages.append(aq.Stage("integrity.repair", unrepaired, absolute=ALBUM_SHARE_BAND))
    stages.extend(_album_tie_stage(name, priority) for name in tie_names)
    if cutoffs_decide(quality):
        stages.append(aq.Stage("reach", reach, absolute=rules.REACH_TIE_HZ))
    stages.append(_album_tie_stage("path", priority))

    ordered, decide = _order_albums(views, stages)
    summaries: dict[str, Mapping[str, Any]] = {}
    for view in views:
        lossy_values = [
            value
            for track in view.tracks
            if not track.header.lossless
            and (value := aq.equivalent_kbps(track.header, quality, transcoded(track))) is not None
        ]
        summaries[view.key] = {
            **album_summary(view.facts, priority),
            "quality_model": "detailed",
            "analysed_share": _share(
                sum(1 for track in view.tracks if track.analysed), len(view.tracks)
            ),
            "mean_equivalent_kbps": _mean(lossy_values),
            "vbr_share": vbr(view),
            "transcoded_tracks": sum(
                1 for track in view.tracks if (found := transcoded(track)) and found.suspected
            ),
            "clipped_tracks": sum(
                1
                for track in view.tracks
                if track.decoded is not None
                and track.decoded.clipped_runs_per_minute >= quality.clipping_runs_per_minute
            ),
            "mean_dynamic_range_db": _mean(
                [
                    track.decoded.dynamic_range_db
                    for track in view.tracks
                    if track.decoded is not None and track.decoded.dynamic_range_db is not None
                ]
            ),
            "mean_loudness_lufs": loudness_of[view.key],
        }
    return AlbumRanking(
        order=tuple(view.key for view in ordered),
        keys={view.key: () for view in views},
        names=tuple(stage.name for stage in stages),
        summaries=summaries,
        decide=decide,
    )


# -- decisions ---------------------------------------------------------------------------------

UnitCode = Literal[
    "kept_best",
    "kept_only",
    "removed_whole",
    "overlap_kept",
    "blocked_kept",
    "split_selection",
]
CopyCode = Literal[
    "per_track_kept",
    "per_track_removed",
    "album_kept",
    "album_copy_removed",
    "album_removed_whole",
    "loose_kept_too",
    "loose_removed",
    # 0.7.85: the best copy of a format class no kept album copy of the group has.
    "format_class_kept",
    # 0.8.36 part DQ: a copy of the other format class in a kept album's folder (an MP3 beside
    # the album's FLAC files) that is better than the copy kept in that class's whole album:
    # kept too, like a better loose copy.
    "class_copy_kept",
]
GroupRule = Literal["per_track", "whole_album", "album_vs_album"]
UNIT_CODES: Final[tuple[str, ...]] = (
    "kept_best",
    "kept_only",
    "removed_whole",
    "overlap_kept",
    "blocked_kept",
    "split_selection",
)


@dataclass(frozen=True, slots=True)
class GroupCopy:
    """One copy of a duplicate group: its path, per-track rank (1 is best) and album unit."""

    path: str
    rank: int
    unit_id: str | None = None
    # 0.7.85: the copy's format class (lossless or lossy).
    lossless: bool = False


@dataclass(frozen=True, slots=True)
class CopyGroup:
    """A proven duplicate group as the album rules see it."""

    group_id: str
    proof_kind: str
    copies: tuple[GroupCopy, ...]


@dataclass(frozen=True, slots=True)
class UnitDecision:
    """What happens to one whole album."""

    unit_id: str
    code: UnitCode
    cluster_id: str | None = None
    rank: int | None = None
    # The kept album that removes this one, or beat it to the first place.
    beaten_by: str | None = None
    decided_by: str | None = None
    detail: Mapping[str, Any] = field(default_factory=dict)

    @property
    def kept(self) -> bool:
        return self.code != "removed_whole"


@dataclass(frozen=True, slots=True)
class CopyDecision:
    """What happens to one copy of a group, and in whose favour it is removed."""

    path: str
    kept: bool
    code: CopyCode
    unit_id: str | None = None
    successor: str | None = None


@dataclass(frozen=True, slots=True)
class GroupDecision:
    group_id: str
    rule: GroupRule
    copies: tuple[CopyDecision, ...]
    units: tuple[str, ...] = ()
    cluster_id: str | None = None

    def copy(self, path: str) -> CopyDecision | None:
        key = path_key(path)
        return next((copy for copy in self.copies if path_key(copy.path) == key), None)

    @property
    def removes(self) -> bool:
        return any(not copy.kept for copy in self.copies)


@dataclass(frozen=True, slots=True)
class AlbumDecisions:
    units: Mapping[str, UnitDecision]
    groups: Mapping[str, GroupDecision]
    # cluster id -> its albums, best first
    clusters: Mapping[str, tuple[str, ...]]
    rankings: Mapping[str, AlbumRanking] = field(default_factory=dict)
    # album -> the groups holding a copy in it
    by_unit: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def unit_groups(self, unit: str) -> tuple[str, ...]:
        return self.by_unit.get(unit, ())


class _Union:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, value: str) -> str:
        self.parent.setdefault(value, value)
        while self.parent[value] != value:
            self.parent[value] = self.parent[self.parent[value]]
            value = self.parent[value]
        return value

    def union(self, left: str, right: str) -> None:
        a, b = self.find(left), self.find(right)
        if a != b:
            self.parent[max(a, b)] = min(a, b)


def cluster_id(units: Iterable[str]) -> str:
    joined = "\n".join(sorted(units))
    return "albums-" + hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def decide_albums(
    groups: Sequence[CopyGroup],
    units: Mapping[str, AlbumUnit],
    *,
    rank_units: Callable[[Sequence[str]], AlbumRanking],
    required_kinds: frozenset[str],
    complete: Callable[[str], bool] = lambda _unit: True,
    blocked: frozenset[str] = frozenset(),
    per_format_class: bool = False,
    unit_lossless: Callable[[str], bool] | None = None,
) -> AlbumDecisions:
    """Apply rule 1 and rule 2 to proven duplicate groups.

    ``rank_units`` ranks the whole albums of one cluster; ``complete(unit)`` says whether every
    file of the album was audited (a removal preview audits only the named files);
    ``blocked`` names albums that must be kept whole (a group of theirs cannot be removed).
    0.7.85: with ``per_format_class`` the best album of each format class
    (``unit_lossless(unit)``) is kept, and an album is removed only for a kept album of its
    own class.
    """

    union = _Union()
    group_units: dict[str, tuple[str, ...]] = {}
    for group in groups:
        found = tuple(sorted({copy.unit_id for copy in group.copies if copy.unit_id is not None}))
        group_units[group.group_id] = found
        for unit in found:
            union.find(unit)
        for left, right in pairwise(found):
            union.union(left, right)
    members: dict[str, list[str]] = defaultdict(list)
    for unit in union.parent:
        members[union.find(unit)].append(unit)
    # Which units share a proven group with each file of an album (the coverage proof).
    covered_by: dict[str, set[str]] = defaultdict(set)
    for group in groups:
        if group.proof_kind not in required_kinds:
            continue
        found = group_units[group.group_id]
        for copy in group.copies:
            if copy.unit_id is not None:
                covered_by[path_key(copy.path)].update(
                    unit for unit in found if unit != copy.unit_id
                )
    decisions: dict[str, UnitDecision] = {}
    clusters: dict[str, tuple[str, ...]] = {}
    rankings: dict[str, AlbumRanking] = {}
    for component in members.values():
        if len(component) == 1:
            (only,) = component
            decisions[only] = UnitDecision(only, "kept_only")
            continue
        identity = cluster_id(component)
        ranking = rank_units(sorted(component))
        rankings[identity] = ranking
        clusters[identity] = ranking.order
        classes = {
            unit: (
                bool(unit_lossless(unit))
                if per_format_class and unit_lossless is not None
                else True
            )
            for unit in ranking.order
        }
        bests: dict[bool, str] = {}
        for unit in ranking.order:
            bests.setdefault(classes[unit], unit)
        best = ranking.order[0]
        decisions[best] = UnitDecision(
            best,
            "kept_best",
            cluster_id=identity,
            rank=1,
            decided_by=ranking.deciding(best, ranking.order[1]),
            detail={"format_class": _class_name(classes[best])} if len(bests) > 1 else {},
        )
        kept = [best]
        for position, unit in enumerate(ranking.order[1:], start=2):
            album = units[unit]
            if bests.get(classes[unit]) == unit:
                # 0.7.85: the best album of the other format class is kept whole too.
                decisions[unit] = UnitDecision(
                    unit,
                    "kept_best",
                    cluster_id=identity,
                    rank=position,
                    decided_by="format_class",
                    detail={"format_class": _class_name(classes[unit])},
                )
                kept.append(unit)
                continue
            class_best = bests[classes[unit]]
            if unit in blocked:
                decisions[unit] = UnitDecision(
                    unit,
                    "blocked_kept",
                    cluster_id=identity,
                    rank=position,
                    beaten_by=best,
                    decided_by=ranking.deciding(best, unit),
                )
                kept.append(unit)
                continue
            covering = next(
                (
                    other
                    for other in kept
                    if classes[other] == classes[unit]
                    and all(other in covered_by[path_key(path)] for path in album.paths)
                ),
                None,
            )
            if covering is not None:
                decisions[unit] = UnitDecision(
                    unit,
                    "removed_whole",
                    cluster_id=identity,
                    rank=position,
                    beaten_by=covering,
                    decided_by=ranking.deciding(covering, unit),
                )
                continue
            missing = [path for path in album.paths if class_best not in covered_by[path_key(path)]]
            uncovered = sorted(
                {album.positions[path_key(path)] for path in missing},
            )
            informed = complete(unit) and all(complete(other) for other in kept)
            decisions[unit] = UnitDecision(
                unit,
                "overlap_kept" if informed else "split_selection",
                cluster_id=identity,
                rank=position,
                beaten_by=class_best,
                decided_by=ranking.deciding(class_best, unit),
                detail={
                    "positions_without_proven_copy": [list(item) for item in uncovered],
                    "files_without_proven_copy": len(missing),
                    "compared_with": class_best,
                },
            )
            kept.append(unit)
    # 0.8.36 part DQ: each album's own format class (the class of most of its tracks).
    unit_classes = (
        {
            unit: bool(unit_lossless(unit))
            for unit in sorted({unit for found in group_units.values() for unit in found})
        }
        if per_format_class and unit_lossless is not None
        else {}
    )
    group_decisions = {
        group.group_id: _group_decision(
            group,
            group_units[group.group_id],
            decisions,
            per_format_class=per_format_class,
            unit_classes=unit_classes,
        )
        for group in groups
    }
    by_unit: dict[str, list[str]] = defaultdict(list)
    for group_id, found in group_units.items():
        for unit in found:
            by_unit[unit].append(group_id)
    return AlbumDecisions(
        units=decisions,
        groups=group_decisions,
        clusters=clusters,
        rankings=rankings,
        by_unit={unit: tuple(groups) for unit, groups in by_unit.items()},
    )


def _class_name(lossless: bool) -> str:
    return "lossless" if lossless else "lossy"


def _group_decision(
    group: CopyGroup,
    found: tuple[str, ...],
    decisions: Mapping[str, UnitDecision],
    *,
    per_format_class: bool = False,
    unit_classes: Mapping[str, bool] | None = None,
) -> GroupDecision:
    copies = sorted(group.copies, key=lambda copy: (copy.rank, path_key(copy.path)))
    if not found:
        winner = copies[0]
        keepers: dict[bool, GroupCopy] = {winner.lossless: winner}
        if per_format_class:
            for copy in copies:
                keepers.setdefault(copy.lossless, copy)
        keeper_paths = {copy.path for copy in keepers.values()}
        return GroupDecision(
            group.group_id,
            "per_track",
            tuple(
                CopyDecision(copy.path, True, "per_track_kept")
                if copy.path in keeper_paths
                else CopyDecision(
                    copy.path,
                    False,
                    "per_track_removed",
                    successor=keepers.get(copy.lossless, winner).path,
                )
                for copy in copies
            ),
        )
    if per_format_class:
        return _class_group_decision(group, found, decisions, copies, unit_classes or {})
    chosen: dict[str, CopyDecision] = {}
    best_of_unit: dict[str, GroupCopy] = {}
    for copy in copies:
        if copy.unit_id is not None:
            best_of_unit.setdefault(copy.unit_id, copy)
    kept_album = [
        best_of_unit[unit]
        for unit in found
        if decisions.get(unit, UnitDecision(unit, "kept_only")).kept
    ]
    kept_album.sort(key=lambda copy: (copy.rank, path_key(copy.path)))
    if not kept_album:
        # Cannot happen (a removed album's every file shares a proven group with a kept
        # album's copy); were it to, no copy in a whole album is removed here.
        decisions = {unit: UnitDecision(unit, "blocked_kept") for unit in found}
        kept_album = sorted(
            (best_of_unit[unit] for unit in found),
            key=lambda copy: (copy.rank, path_key(copy.path)),
        )
    loose = [copy for copy in copies if copy.unit_id is None]
    keep_loose = loose[0] if loose and kept_album and loose[0].rank < kept_album[0].rank else None
    kept_paths = [copy.path for copy in kept_album] + (
        [] if keep_loose is None else [keep_loose.path]
    )
    best_kept = min(
        (copy for copy in copies if copy.path in kept_paths),
        key=lambda copy: (copy.rank, path_key(copy.path)),
    )
    for copy in copies:
        unit = copy.unit_id
        if unit is None:
            chosen[copy.path] = (
                CopyDecision(copy.path, True, "loose_kept_too")
                if copy is keep_loose
                else CopyDecision(copy.path, False, "loose_removed", successor=best_kept.path)
            )
            continue
        decision = decisions.get(unit, UnitDecision(unit, "kept_only"))
        if decision.kept:
            winner = best_of_unit[unit]
            chosen[copy.path] = (
                CopyDecision(copy.path, True, "album_kept", unit_id=unit)
                if copy is winner
                else CopyDecision(
                    copy.path, False, "album_copy_removed", unit_id=unit, successor=winner.path
                )
            )
            continue
        covering = best_of_unit.get(decision.beaten_by or "")
        chosen[copy.path] = CopyDecision(
            copy.path,
            False,
            "album_removed_whole",
            unit_id=unit,
            successor=(covering or best_kept).path,
        )
    return GroupDecision(
        group.group_id,
        "album_vs_album" if len(found) >= 2 else "whole_album",
        tuple(chosen[copy.path] for copy in copies),
        units=found,
        cluster_id=next(
            (
                decisions[unit].cluster_id
                for unit in found
                if unit in decisions and decisions[unit].cluster_id
            ),
            None,
        ),
    )


def _class_group_decision(
    group: CopyGroup,
    found: tuple[str, ...],
    decisions: Mapping[str, UnitDecision],
    copies: Sequence[GroupCopy],
    unit_classes: Mapping[str, bool] | None = None,
) -> GroupDecision:
    """0.7.85 (``per_format_class``): a group touching whole albums, the best copy of each
    format class kept.

    The kept albums keep their best copy of the group (``album_kept``); for each format class
    the kept albums' copies lack, the best copy of that class is kept (``format_class_kept``: a
    loose copy, or a second copy in a kept album's folder); a loose copy of a class the kept
    albums have is kept when it ranks better than their copy (``loose_kept_too``, rule 1). The
    other copies are removed in favour of the kept copy of their own class.

    0.8.36 part DQ: a copy of the other format class in a kept album's folder (``unit_classes``:
    each album's own class), an MP3 beside the album's FLAC files say, counts like a loose copy
    of its class: kept too (``class_copy_kept``) when it ranks better than the copy kept in that
    class's whole album. Before, the 240 kbps MP3s in a FLAC album's folder were removed for a
    128 kbps album copy elsewhere, against the best copy of each format class.
    """

    classes = unit_classes or {}

    def off_class(copy: GroupCopy) -> bool:
        own = classes.get(copy.unit_id or "")
        return own is not None and own != copy.lossless

    def decision_of(unit: str) -> UnitDecision:
        return decisions.get(unit, UnitDecision(unit, "kept_only"))

    best_of_unit: dict[str, GroupCopy] = {}
    for copy in copies:
        if copy.unit_id is not None:
            best_of_unit.setdefault(copy.unit_id, copy)
    if not any(decision_of(unit).kept for unit in found):
        # Cannot happen (a removed album's every file shares a proven group with a kept
        # album's copy); were it to, no copy in a whole album is removed here.
        decisions = {unit: UnitDecision(unit, "blocked_kept") for unit in found}
    winners = {best_of_unit[unit].path for unit in found if decision_of(unit).kept}
    chosen: dict[str, CopyDecision] = {}
    kept_by_class: dict[bool, GroupCopy] = {}
    for copy in copies:
        if copy.path in winners:
            chosen[copy.path] = CopyDecision(copy.path, True, "album_kept", unit_id=copy.unit_id)
            kept_by_class.setdefault(copy.lossless, copy)
    album_classes = set(kept_by_class)
    for lossless in (True, False):
        candidates = [
            copy
            for copy in copies
            if copy.lossless is lossless
            and copy.path not in chosen
            and (copy.unit_id is None or decision_of(copy.unit_id).kept)
        ]
        if not candidates:
            continue
        first = candidates[0]
        if lossless not in album_classes:
            chosen[first.path] = CopyDecision(
                first.path, True, "format_class_kept", unit_id=first.unit_id
            )
            kept_by_class.setdefault(lossless, first)
            continue
        album_copy = kept_by_class[lossless]
        if first.unit_id is None and first.rank < album_copy.rank:
            chosen[first.path] = CopyDecision(first.path, True, "loose_kept_too")
        elif off_class(first) and first.rank < album_copy.rank:
            chosen[first.path] = CopyDecision(
                first.path, True, "class_copy_kept", unit_id=first.unit_id
            )
    kept_copies = sorted(
        (copy for copy in copies if copy.path in chosen),
        key=lambda copy: (copy.rank, path_key(copy.path)),
    )
    best_kept = kept_copies[0]
    # Each removed copy is removed in favour of the best kept copy of its own class.
    best_by_class: dict[bool, GroupCopy] = {}
    for copy in kept_copies:
        best_by_class.setdefault(copy.lossless, copy)
    for copy in copies:
        if copy.path in chosen:
            continue
        own = best_by_class.get(copy.lossless, best_kept)
        unit = copy.unit_id
        if unit is None:
            chosen[copy.path] = CopyDecision(copy.path, False, "loose_removed", successor=own.path)
            continue
        decision = decision_of(unit)
        if decision.kept:
            chosen[copy.path] = CopyDecision(
                copy.path, False, "album_copy_removed", unit_id=unit, successor=own.path
            )
            continue
        covering = best_of_unit.get(decision.beaten_by or "")
        chosen[copy.path] = CopyDecision(
            copy.path,
            False,
            "album_removed_whole",
            unit_id=unit,
            successor=(covering or own).path,
        )
    return GroupDecision(
        group.group_id,
        "album_vs_album" if len(found) >= 2 else "whole_album",
        tuple(chosen[copy.path] for copy in copies),
        units=found,
        cluster_id=next(
            (
                decisions[unit].cluster_id
                for unit in found
                if unit in decisions and decisions[unit].cluster_id
            ),
            None,
        ),
    )


# -- words -------------------------------------------------------------------------------------


def unit_sentence(
    decision: UnitDecision, units: Mapping[str, AlbumUnit], ranking: AlbumRanking | None = None
) -> str:
    """Why one whole album is kept or removed, as a sentence."""

    album = units[decision.unit_id]
    where = f"{album.label()} in {album.folder}"
    other = units.get(decision.beaten_by or "")
    there = "" if other is None else f"{other.label()} in {other.folder}"
    criterion = album_criterion_label(decision.decided_by)
    if decision.code == "kept_only":
        return f"The whole album {where} is kept whole."
    if decision.code == "kept_best":
        count = 0 if ranking is None else len(ranking.order)
        kind = decision.detail.get("format_class")
        if decision.decided_by == "format_class" and kind:
            return (
                f"The whole album {where} is the best {kind} album of {count} whole copies of "
                f"the album. Your {rules.FORMAT_CLASS_SETTING} setting keeps the best album "
                "of each format class whole."
            )
        return (
            f"The whole album {where} is the best of {count} whole copies of the album "
            f"(it has {criterion}); it is kept whole."
        )
    if decision.code == "removed_whole":
        return (
            f"The whole album {where} loses to {there} (that album has {criterion}); every "
            "track of it has a proven copy there, so it is removed whole."
        )
    if decision.code == "overlap_kept":
        missing = len(decision.detail.get("positions_without_proven_copy") or [])
        return (
            f"The albums {where} and {there} only partly overlap. "
            f"Tracks on the first with no proven copy on the second · {missing}. "
            "Both albums are kept whole."
        )
    if decision.code == "blocked_kept":
        return (
            f"The whole album {where} would be removed for {there}, but another of its tracks "
            "cannot be removed; an album is removed whole or not at all, so it is kept."
        )
    return (
        f"The whole album {where} loses to {there}, but the selection names only some of the "
        "two albums' files. Select every file of both albums to remove the losing album whole."
    )


def copy_sentence(
    copy: CopyDecision,
    decisions: Mapping[str, UnitDecision],
    units: Mapping[str, AlbumUnit],
    *,
    kept_album_unit: str | None = None,
) -> str:
    """Why one copy of a group is kept or removed under the album rules, as a sentence."""

    unit = units.get(copy.unit_id or "")
    if copy.code == "album_kept" and unit is not None:
        return (
            f"This copy is part of the whole album {unit.label()} in {unit.folder}; a copy in "
            "a whole album is never removed for a loose copy."
        )
    if copy.code == "album_copy_removed" and unit is not None:
        return (
            f"This is a second copy of a track of the whole album {unit.label()} in the same "
            "folder; the album keeps its best copy, so the album stays whole."
        )
    if copy.code == "album_removed_whole" and unit is not None:
        decision = decisions.get(unit.unit_id)
        other = units.get("" if decision is None else decision.beaten_by or "")
        return (
            f"This copy is part of the whole album {unit.label()} in {unit.folder}, which is "
            "removed whole: "
            + (
                "another whole copy of the album is better"
                if other is None
                else f"{other.label()} in {other.folder} is the better whole copy (it has "
                f"{album_criterion_label(decision.decided_by if decision else None)})"
            )
            + " and holds a proven copy of every one of its tracks."
        )
    kept = units.get(kept_album_unit or "")
    album = "a whole album" if kept is None else f"the whole album {kept.label()}"
    if copy.code == "loose_kept_too":
        return (
            f"This loose copy has better audio than the copy in {album}; both are kept (the "
            "album stays whole)."
        )
    if copy.code == "class_copy_kept":
        where = "" if unit is None else f" in the folder of {unit.label()}"
        return (
            f"This copy{where} is of the other format class than that album and has better "
            f"audio than its class's copy in {album}; both are kept (the best copy of each "
            "format class, and the album stays whole)."
        )
    if copy.code == "loose_removed":
        return f"This loose copy ranks below the copy kept in {album}."
    if copy.code == "format_class_kept":
        return (
            "This is the best copy of its format class (lossless or lossy) in the group. "
            f"Your {rules.FORMAT_CLASS_SETTING} setting keeps the best copy of each class."
        )
    return ""


__all__ = [
    "ALBUM_CRITERIA_LABELS",
    "DEFAULT_MIN_TRACKS",
    "MIN_TRACKS_RANGE",
    "UNIT_CODES",
    "AlbumDecisions",
    "AlbumFacts",
    "AlbumRanking",
    "AlbumTrack",
    "AlbumUnit",
    "CopyCode",
    "CopyDecision",
    "CopyGroup",
    "GroupCopy",
    "GroupDecision",
    "GroupRule",
    "UnitCode",
    "UnitDecision",
    "album_criteria",
    "album_criterion_label",
    "album_summary",
    "album_unit_key",
    "best_copies",
    "cluster_id",
    "copy_sentence",
    "decide_albums",
    "folder_key",
    "path_key",
    "rank_albums",
    "unit_id",
    "unit_sentence",
    "whole_album_units",
]
