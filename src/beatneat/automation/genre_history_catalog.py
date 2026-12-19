"""The Genres over time operations' names and catalog text (``analytics.genres.*``).

Kept apart from ``genre_history_operations`` so the catalog (``automation/service``) lists them
without importing the reads. Every one is read-only: SQL over the local database, never a media
file, a write or a network request.
"""

from __future__ import annotations

from typing import Final

RETIRED_PLAYED_BY_YEAR: Final = "analytics.genres.played_by_year"
PLAYED_BY_YEAR_MOVED: Final = (
    "Played by year moved to analytics.genres.owned_played. Set basis to played."
)

_FILTERS: Final = (
    "`filters` (`folders`, `genres`, `year_from`, `year_to` and `year_by` set to "
    "`release` by default, `original` or `added`, as `analytics.metrics` takes them)"
)
_RANGE: Final = (
    "top-level `year_from` and `year_to` together for older clients (new clients should use "
    "`filters` for track ranges), `year_by` as an alias for `basis` (both names must agree "
    "when supplied together)"
)
_YEARS: Final = (
    f"{_RANGE}, `basis` (`original`, `release` or `added`: the year the range counts by; "
    "default the `genres_over_time_year` setting; `played` is refused here: this figure counts "
    "each track by its own year)"
)
# 0.8.64: Played in, on the figures that can place plays at the year they were played.
_PLAYED: Final = (
    "`played` (Played in) places each play at the year it was played (Plex's play history): "
    "the range keeps those years' plays, plays without a date are left out of it, and every "
    "mark is a mark by the year played (`select` counts its tracks again from the plays)"
)
_MARKS: Final = (
    "Pass a `mark` to `analytics.genres.select` to list its exact tracks. It includes a "
    "`facet` for Library. If the full genre names do not fit, the count stays and `mark` "
    "is null. Skip null marks."
)
_LIMITS: Final = (
    "Limits: one shared read of the Library's tracks (about 1.5 s for 150,000 tracks), "
    "remembered until the Library changes; each figure then takes well under a second."
)

GENRE_HISTORY_SUMMARIES: Final[dict[str, str]] = {
    "analytics.genres.series": (
        "Read the major genre families (or one family's genres) per year or decade, for the "
        "streamgraph, the share chart, the decade grid and small multiples. Arguments: `level` "
        "(`family` default, or `genre`), `grain` (`decade` default, or `year`), `measure` "
        "(`tracks` default, `albums`, `artists` or `plays`), `basis` (`original`, `release`, "
        "`added` or `played`; default the `genres_over_time_year` setting; "
        f"{_PLAYED}; with `played` the measure is `plays`, its default), `family` (one family's "
        "genres), `top` (genres kept, 1-100, default 12; the rest fold into Other genres), "
        "`plays_source` (`plex`, `jriver` or `kodi`: one source's plays), `account` (whose Plex "
        "plays, as `analytics.genres.owned_played` takes it), "
        f"{_RANGE}, {_FILTERS}. Result: "
        "`periods`, `keys`, `labels`, `cells` (period, key, value, share, tracks, mark and each "
        "source's plays), the `unknown` year's cells (with `played`: the plays without a date), "
        "totals, `key_tracks` (with `played`: each key's tracks, each once), `plays_sources`, "
        f"`plays_account` and the data `version`. {_MARKS} With many named genres (about 35 "
        "or more of ordinary length), Other genres can have a null `mark`. Ask again with a "
        f"smaller `top` to open it. Safety: read-only. {_LIMITS}"
    ),
    "analytics.genres.overview": (
        "Read every genre of the Library with its family, its depth in the family tree and its "
        "tracks, the median and the top ten, each family's totals, the map's coverage and "
        "every stored genre spelling with how it was placed (the names-to-families board). "
        f"Arguments: {_YEARS}, {_FILTERS}. {_MARKS} Safety: read-only. {_LIMITS}"
    ),
    "analytics.genres.flows": (
        "Read how artists' main family moves from one decade to the next, for a sankey. "
        "Arguments: `unit` (`artists` default: track artists, or `album_artists`), `basis` "
        "(not `played`), `sample` (members listed per flow, 0-100, default 10), "
        f"{_RANGE}, {_FILTERS}. Result: `decades`, "
        "`nodes` (decade and family, with members and tracks), `links` (from and to decade and "
        "family, members, albums, tracks, the first members and the mark), `members` and "
        f"`left_out`. {_MARKS} Safety: read-only. {_LIMITS}"
    ),
    "analytics.genres.flow_members": (
        "List every member of one decade flow. Arguments: `mark` (a flow link's `mark`), "
        f"{_FILTERS}. Result: the `link` and its `members` (name, tracks in each decade). "
        "Safety: read-only."
    ),
    "analytics.genres.graph": (
        "Read the genre network: genres as nodes, joined when they share tracks (or albums) with "
        "a lift, and by the bundled MusicBrainz relationships (subgenre of, influenced by, "
        "fusion of). Arguments: `scope` (`track` default, or `album`), `max_nodes` (1-500, "
        "default 60), `max_edges` (0-2,000, default 150), `min_tracks` (default 5), "
        "`min_together` (default 3), `min_lift` (default 1.0), `family`, `relations` (default "
        f"true), {_YEARS}, {_FILTERS}. Result: `nodes`, `edges`, the limits and how many "
        "were left out. "
        f"{_MARKS} Safety: read-only. {_LIMITS}"
    ),
    "analytics.genres.taxonomy": (
        "Read the family tree: each family, its genres by tracks and each genre's top artists, "
        "for the genre wheel and the radial tree. Arguments: `genres_per_family` (0-200, "
        "default 12), `artists_per_genre` (0-50, default 5), "
        f"{_YEARS}, {_FILTERS}. {_MARKS} Safety: "
        "read-only."
    ),
    "analytics.genres.artists": (
        "Find the Library's artists (artist or album artist) by name, most tracks first, with "
        "their spellings, tracks and albums. Arguments: `text` (part of a name; empty lists the "
        "artists with the most tracks), `limit` (1-200, default 20), `matching` (`variants`: "
        "spellings that differ only slightly together, or `exact`; default the "
        "`genres_over_time_artist_names` setting), `albums_and_songs` (true also finds `albums` "
        "and `songs` by title, with `limit` for each), "
        f"{_YEARS}, {_FILTERS}. Safety: read-only."
    ),
    "analytics.genres.evolution": (
        "Read how one or more artists' genres changed over time: their albums in release order "
        "with title, year, cover reference (the track whose embedded cover the Albums view "
        "shows), family, genre and mood mixes, and their tracks grouped by `grouping`. "
        "Arguments: `artists` (1-8 names), `grouping` (`genre` default, `family`, `style`, "
        "`mood`, `tempo` or `key`), `basis` (not `played`), `matching`, `compare` (1-8 more "
        f"names: the two side by side), {_RANGE}, {_FILTERS}. {_MARKS} Safety: read-only."
    ),
    "analytics.genres.owned_played": (
        "Compare what the Library owns with what is played: each family's (or genre's) share of "
        "the tracks beside its share of the plays from Plex, JRiver and Kodi, per source and "
        "combined by the `genres_over_time_plays` setting. Plex's plays come from its last "
        "whole-library read (`plex.plays.read`), matched by path. Arguments: `level` (`family` "
        "default, or `genre`), `family`, `account` (whose Plex plays: empty for everyone in "
        "the Plex Home, else one account's name; default the `genres_over_time_plays_account` "
        f"setting), {_RANGE}, `basis` (`original`, `release`, `added` or `played`: with "
        "`played` every track you own counts and the plays are those of the years played; "
        f"default the `genres_over_time_year` setting), {_FILTERS}. With `basis: played` the "
        "`by_year` comparison adds each year's plays, the share of tracks you own, and plays "
        "without dates (all years only). Its `rows` and `cells` include marks and track counts. "
        "`track_count` and `played_tracks` always count distinct tracks owned and played at "
        "least once, in every row and across all rows. `most_played` names up to three artists, "
        "and a row's `played_mark` opens its songs played at least once. Add `released` (such as "
        "`1965-1975`) to a row's `mark` or `played_mark` to keep the songs first released in "
        "those years. Set `period` to `all_time` for original "
        "release-year ownership and plays and the total plays without dates. `last_12_months` "
        "keeps the first day counted in each played mark as `plays_since` (Unix seconds), "
        "excludes plays without dates and "
        "counts plays with dates in that period and keeps the same owned tracks. The year-by-year "
        "note reports how many plays lack dates. With either period, `release_years` gives "
        "up to 1,000 fields by original year. `release_years_total` gives the full field count "
        "and `release_years_limit` the cap. Use a family or a narrower range to read fewer. "
        "`year_totals`, `dated_by_source` and `undated_by_source` give the totals. "
        f"{_MARKS} Safety: read-only; the plays are read from each program's local copy."
    ),
    "analytics.genres.grid": (
        "Read the mood and tempo landscape (`rows_by` `mood`, `columns_by` `tempo`, the "
        "defaults) or the key and tempo wheel (`rows_by` `key`): the tracks of each cell with "
        "their family mix. A key by tempo grid adds `key_wheel`, the relative major and minor "
        "keys by wheel number, four tempo bands, exact grouped marks, and compatibility reasons. "
        "A key's `tempos` counts its tracks in steps of 5 BPM from 60 to 200. "
        "Use `mood_axis` (`brightness` or `intensity`) for a tempo density "
        "map with genre family centres. `mood_across` `energy` puts the energy reading across "
        "the brightness map instead of the tempo. `style` adds the centre of one genre. Pass "
        "`mood_box` as four ordered numbers (minimum and "
        "maximum BPM, or energy, then minimum and maximum mood) for its track and artist counts, "
        "middle years and top families and moods. The inclusive limits in `extent` and `box` keep "
        "their full precision. A key mark can group equivalent spellings in `keys`. "
        "Arguments: `rows_by`, `columns_by`, `mood_axis`, `mood_across`, "
        "`mood_box`, `style`, `family`, "
        f"{_YEARS}, {_FILTERS}. {_MARKS} "
        "Safety: read-only."
    ),
    "analytics.genres.fingerprints": (
        "Read artists' genre fingerprints: their shares on one wheel of seven families "
        "(`wheel_families`), each with up to three of its most common styles (`spokes`). The "
        "wheel stays the same across filters. Likeness (`likeness_pct`) is half the families and "
        "half the styles two artists share, and needs a fifth of an artist's songs on the wheel. "
        "Arguments: `artists` (1-100, default 24), `genres` (1-50, default 8), `pins` (up to 24 "
        "objects with one `artist` name, `album` key or `song` track id, returned in `pinned`), "
        "`similar_to` (an artist or album key from this figure), `sort` (`tracks` default or "
        "`similarity`). "
        f"`matching`, {_YEARS}, {_FILTERS}. Safety: read-only."
    ),
    "analytics.genres.lifecycles": (
        "Read each genre's (or family's) life over the years: first, peak and last year and its "
        "value per year. Arguments: `level` (`genre` default, or `family`), `basis` (not "
        "`played`: `analytics.genres.series` with `grain` `year` is each family's plays per "
        f"year played), `family`, `top` (1-60, default 24), {_RANGE}, {_FILTERS}. {_MARKS} "
        "Safety: read-only."
    ),
    "analytics.genres.select": (
        "Open the tracks of one or more Genres over time marks, as the desktop's Show tracks "
        "opens them in Library: the drill-down, the exact count and a page of the Library's "
        "rows. Arguments: `marks` (1-256 marks from any analytics.genres figure: the tracks of "
        "any of them), `level` (`tracks`, `albums` or `artists`: what the figure counted), "
        f"`label`, {_FILTERS}, `limit` (0-500, default 100), `offset`. Result: `drill`, "
        "`total`, `items` (the Library's rows), `count` and `level`. Safety: read-only."
    ),
}
GENRE_HISTORY_OPERATIONS: Final[tuple[str, ...]] = tuple(GENRE_HISTORY_SUMMARIES)

__all__ = ["GENRE_HISTORY_OPERATIONS", "GENRE_HISTORY_SUMMARIES"]
