"""Offline Analytics display labels. Keep metric and tab keys in the data model."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from PySide6.QtCore import QDate

from beatneat.application.library_analytics import (
    AnalyticsTab,
    MetricResult,
    MetricRow,
    day_label,
    month_label,
    sample_rate_label,
)
from beatneat.messages import Message, display_date, display_locale, display_number, viewing_draft
from beatneat.ui import review_messages as words

_TABS = {
    "overview": (words.ANALYTICS_TAB_OVERVIEW, words.ANALYTICS_DESCRIPTION_OVERVIEW),
    "collection": (words.ANALYTICS_TAB_COLLECTION, words.ANALYTICS_DESCRIPTION_COLLECTION),
    "formats": (words.ANALYTICS_TAB_FORMATS, words.ANALYTICS_DESCRIPTION_FORMATS),
    "lengths": (words.ANALYTICS_TAB_LENGTHS, words.ANALYTICS_DESCRIPTION_LENGTHS),
    "time": (words.ANALYTICS_TAB_TIME, words.ANALYTICS_DESCRIPTION_TIME),
    "genres": (words.ANALYTICS_TAB_GENRES, words.ANALYTICS_DESCRIPTION_GENRES),
    "artists": (words.ANALYTICS_TAB_ARTISTS, words.ANALYTICS_DESCRIPTION_ARTISTS),
    "health": (words.ANALYTICS_TAB_HEALTH, words.ANALYTICS_DESCRIPTION_HEALTH),
    "changes": (words.ANALYTICS_TAB_CHANGES, words.ANALYTICS_DESCRIPTION_CHANGES),
    "plex": (words.ANALYTICS_TAB_PLEX, words.ANALYTICS_DESCRIPTION_PLEX),
    "providers": (words.ANALYTICS_TAB_PROVIDERS, words.ANALYTICS_DESCRIPTION_PROVIDERS),
}
_TITLES = {
    "library_kpis": words.ANALYTICS_METRIC_LIBRARY_KPIS,
    "tracks_by_format": words.ANALYTICS_METRIC_TRACKS_BY_FORMAT,
    "bytes_by_format": words.ANALYTICS_METRIC_BYTES_BY_FORMAT,
    "tracks_by_bitrate": words.ANALYTICS_METRIC_TRACKS_BY_BITRATE,
    "tracks_by_sample_rate": words.ANALYTICS_METRIC_TRACKS_BY_SAMPLE_RATE,
    "lossless_share": words.ANALYTICS_METRIC_LOSSLESS_SHARE,
    "tracks_by_channels": words.ANALYTICS_METRIC_TRACKS_BY_CHANNELS,
    "tracks_by_length": words.ANALYTICS_METRIC_TRACKS_BY_LENGTH,
    "length_kpis": words.ANALYTICS_METRIC_LENGTH_KPIS,
    "longest_tracks": words.ANALYTICS_METRIC_LONGEST_TRACKS,
    "tracks_by_decade": words.ANALYTICS_METRIC_TRACKS_BY_DECADE,
    "tracks_by_year": words.ANALYTICS_METRIC_TRACKS_BY_YEAR,
    "albums_by_decade": words.ANALYTICS_METRIC_ALBUMS_BY_DECADE,
    "tracks_by_genre": words.ANALYTICS_METRIC_TRACKS_BY_GENRE,
    "albums_by_genre": words.ANALYTICS_METRIC_ALBUMS_BY_GENRE,
    "genre_kpis": words.ANALYTICS_METRIC_GENRE_KPIS,
    "artists_by_debut_decade": words.ANALYTICS_METRIC_ARTISTS_BY_DEBUT_DECADE,
    "artists_by_decade": words.ANALYTICS_METRIC_ARTISTS_BY_DECADE,
    "top_artists": words.ANALYTICS_METRIC_TOP_ARTISTS,
    "album_completeness": words.ANALYTICS_METRIC_ALBUM_COMPLETENESS,
    "compilations": words.ANALYTICS_METRIC_COMPILATIONS,
    "identification": words.ANALYTICS_METRIC_IDENTIFICATION,
    "fingerprints": words.ANALYTICS_METRIC_FINGERPRINTS,
    "recording_confidence": words.ANALYTICS_METRIC_RECORDING_CONFIDENCE,
    "covers": words.ANALYTICS_METRIC_COVERS,
    "cover_sizes": words.ANALYTICS_METRIC_COVER_SIZES,
    "missing_fields": words.ANALYTICS_METRIC_MISSING_FIELDS,
    "audio_check": words.ANALYTICS_METRIC_AUDIO_CHECK,
    "decode_check": words.ANALYTICS_METRIC_DECODE_CHECK,
    "audio_origin": words.ANALYTICS_METRIC_AUDIO_ORIGIN,
    "duplicate_kpis": words.ANALYTICS_METRIC_DUPLICATE_KPIS,
    "storage_by_folder": words.ANALYTICS_METRIC_STORAGE_BY_FOLDER,
    "first_scanned_by_month": words.ANALYTICS_METRIC_FIRST_SCANNED_BY_MONTH,
    "library_size_over_time": words.ANALYTICS_METRIC_LIBRARY_SIZE_OVER_TIME,
    "health_over_time": words.ANALYTICS_METRIC_HEALTH_OVER_TIME,
    "backlog_over_time": words.ANALYTICS_METRIC_BACKLOG_OVER_TIME,
    "changes_by_month": words.ANALYTICS_METRIC_CHANGES_BY_MONTH,
    "changes_by_week": words.ANALYTICS_METRIC_CHANGES_BY_WEEK,
    "moves_by_month": words.ANALYTICS_METRIC_MOVES_BY_MONTH,
    "change_kpis": words.ANALYTICS_METRIC_CHANGE_KPIS,
    "removals_by_month": words.ANALYTICS_METRIC_REMOVALS_BY_MONTH,
    "plex_syncs_by_month": words.ANALYTICS_METRIC_PLEX_SYNCS_BY_MONTH,
    "plex_repairs": words.ANALYTICS_METRIC_PLEX_REPAIRS,
    "provider_lookups": words.ANALYTICS_METRIC_PROVIDER_LOOKUPS,
    "provider_outcomes": words.ANALYTICS_METRIC_PROVIDER_OUTCOMES,
    "provider_requests_by_month": words.ANALYTICS_METRIC_PROVIDER_REQUESTS_BY_MONTH,
    "provider_errors": words.ANALYTICS_METRIC_PROVIDER_ERRORS,
    "provider_cache": words.ANALYTICS_METRIC_PROVIDER_CACHE,
    "provider_cache_freshness": words.ANALYTICS_METRIC_PROVIDER_CACHE_FRESHNESS,
}


def _known(label: str, message: Message | None) -> str:
    """Leave custom, unrecognized and newer service text intact."""

    return message() if message is not None and label == message.text else label


def tab_labels(item: AnalyticsTab) -> tuple[str, str]:
    title, description = _TABS.get(item.tab, (None, None))
    return _known(item.title, title), _known(item.description, description)


def metric_title(metric: str, title: str) -> str:
    return _known(title, _TITLES.get(metric)) if viewing_draft() else title


# Only known metric/key pairs have built-in row labels. A genre, artist, folder,
# file name or provider can have exactly the same spelling as one of these.
_ROWS: dict[str, dict[str, Message]] = {
    "tracks_by_bitrate": {
        "under_128": words.ANALYTICS_LABEL_UNDER_128,
        "128_to_191": words.ANALYTICS_LABEL_128_191,
        "192_to_255": words.ANALYTICS_LABEL_192_255,
        "256_to_319": words.ANALYTICS_LABEL_256_319,
        "320_to_499": words.ANALYTICS_LABEL_320_499,
        "500_and_over": words.ANALYTICS_LABEL_500_OVER,
        "unknown": words.ANALYTICS_LABEL_UNKNOWN,
    },
    "tracks_by_channels": {
        "1": words.ANALYTICS_LABEL_MONO,
        "2": words.ANALYTICS_LABEL_STEREO,
        "more": words.ANALYTICS_LABEL_MORE,
        "unknown": words.ANALYTICS_LABEL_UNKNOWN,
    },
    "tracks_by_length": {
        "under_1_min": words.ANALYTICS_LABEL_UNDER_MIN,
        "1_to_2_min": words.ANALYTICS_LABEL_1_MIN,
        "2_to_3_min": words.ANALYTICS_LABEL_2_MIN,
        "3_to_4_min": words.ANALYTICS_LABEL_3_MIN,
        "4_to_5_min": words.ANALYTICS_LABEL_4_MIN,
        "5_to_7_min": words.ANALYTICS_LABEL_5_MIN,
        "7_to_10_min": words.ANALYTICS_LABEL_7_MIN,
        "10_to_20_min": words.ANALYTICS_LABEL_10_MIN,
        "20_min_and_over": words.ANALYTICS_LABEL_20_MIN,
        "unknown": words.ANALYTICS_LABEL_UNKNOWN,
    },
    "lossless_share": {
        "lossless": words.ANALYTICS_LABEL_LOSSLESS,
        "lossy": words.ANALYTICS_LABEL_LOSSY,
    },
    "recording_confidence": {
        "certain": words.ANALYTICS_LABEL_CERTAIN,
        "likely": words.ANALYTICS_LABEL_LIKELY,
        "review": words.ANALYTICS_LABEL_REVIEW,
        "unmatched": words.ANALYTICS_LABEL_UNMATCHED,
        "none": words.ANALYTICS_LABEL_NONE_RESEARCH,
    },
    "identification": {
        "identified": words.ANALYTICS_LABEL_IDENTIFIED,
        "ambiguous": words.ANALYTICS_LABEL_AMBIGUOUS,
        "unresolved": words.ANALYTICS_LABEL_UNRESOLVED,
        "failed": words.ANALYTICS_LABEL_FAILED,
        "blocked": words.ANALYTICS_LABEL_BLOCKED,
        "querying": words.ANALYTICS_LABEL_QUERYING,
        "queued": words.ANALYTICS_LABEL_QUEUED,
        "not_started": words.ANALYTICS_LABEL_UNIDENTIFIED,
    },
    "fingerprints": {
        "ready": words.ANALYTICS_LABEL_FINGERPRINTED,
        "not_started": words.ANALYTICS_LABEL_NOT_FINGERPRINTED,
        "queued": words.ANALYTICS_LABEL_QUEUED,
        "running": words.ANALYTICS_LABEL_FINGERPRINTING,
        "blocked": words.ANALYTICS_LABEL_BLOCKED,
        "failed": words.ANALYTICS_LABEL_FAILED,
        "too_short": words.ANALYTICS_LABEL_TOO_SHORT,
    },
    "covers": {
        "embedded": words.ANALYTICS_LABEL_EMBEDDED,
        "reviewed": words.ANALYTICS_LABEL_REVIEWED,
        "none": words.ANALYTICS_LABEL_NO_COVER,
    },
    "cover_sizes": {
        "under_300": words.ANALYTICS_LABEL_UNDER_300,
        "300_to_499": words.ANALYTICS_LABEL_300_499,
        "500_to_999": words.ANALYTICS_LABEL_500_999,
        "1000_to_1499": words.ANALYTICS_LABEL_1000_1499,
        "1500_and_over": words.ANALYTICS_LABEL_1500_OVER,
        "unreadable": words.ANALYTICS_LABEL_UNREADABLE,
        "not_read": words.ANALYTICS_LABEL_NOT_READ,
    },
    "album_completeness": {
        "complete": words.ANALYTICS_LABEL_COMPLETE,
        "missing_tracks": words.ANALYTICS_LABEL_MISSING_TRACKS,
        "no_track_total": words.ANALYTICS_LABEL_NO_TOTAL,
    },
    "compilations": {
        "single_artist": words.ANALYTICS_LABEL_SINGLE_ARTIST,
        "various_artists": words.ANALYTICS_LABEL_VARIOUS,
    },
    "missing_fields": {
        "title": words.ANALYTICS_LABEL_TITLE,
        "artist": words.ANALYTICS_LABEL_ARTIST,
        "album": words.ANALYTICS_LABEL_ALBUM,
        "album_artist": words.ANALYTICS_LABEL_ALBUM_ARTIST,
        "year": words.ANALYTICS_LABEL_YEAR,
        "genre": words.ANALYTICS_LABEL_GENRE,
        "track_number": words.ANALYTICS_LABEL_TRACK_NUMBER,
        "cover": words.ANALYTICS_LABEL_COVER,
    },
    "audio_check": {
        "pass": words.ANALYTICS_LABEL_PASS,
        "attention": words.ANALYTICS_LABEL_ATTENTION,
        "fail": words.ANALYTICS_LABEL_FAILED,
        "outdated": words.ANALYTICS_LABEL_OUTDATED,
        "not_checked": words.ANALYTICS_LABEL_NOT_CHECKED,
    },
    "decode_check": {
        "verified": words.ANALYTICS_LABEL_VERIFIED,
        "decoded_not_fully_checked": words.ANALYTICS_LABEL_INCOMPLETE,
        "attention": words.ANALYTICS_LABEL_WORTH,
        "damaged": words.ANALYTICS_LABEL_DAMAGED,
        "undecodable": words.ANALYTICS_LABEL_UNDECODABLE,
    },
    "audio_origin": {
        "genuine_lossless": words.ANALYTICS_LABEL_GENUINE,
        "probably_lossy_origin": words.ANALYTICS_LABEL_PROBABLY,
        "upsampled": words.ANALYTICS_LABEL_UPSAMPLED,
        "padded_bit_depth": words.ANALYTICS_LABEL_PADDED,
        "uncertain": words.ANALYTICS_LABEL_UNCERTAIN,
    },
    "provider_outcomes": {
        "found": words.ANALYTICS_LABEL_FOUND,
        "no_match": words.ANALYTICS_LABEL_NO_MATCH,
        "failed": words.ANALYTICS_LABEL_FAILED,
        "open": words.ANALYTICS_LABEL_WAITING,
    },
    "provider_errors": {
        "none": words.ANALYTICS_LABEL_NO_RESPONSE,
    },
    "provider_cache": {
        "playlist-copies": words.ANALYTICS_LABEL_PLAYLIST_COPIES,
    },
    "provider_cache_freshness": {
        "fresh": words.ANALYTICS_LABEL_FRESH,
        "expired": words.ANALYTICS_LABEL_EXPIRED,
    },
    "plex_repairs": {
        "plex_album_merge_events": words.ANALYTICS_LABEL_MERGE,
        "plex_artist_repair_events": words.ANALYTICS_LABEL_ARTIST_REPAIR,
        "plex_regroup_events": words.ANALYTICS_LABEL_REGROUP,
        "plex_poster_repair_events": words.ANALYTICS_LABEL_POSTER,
        "plex_agent_match_events": words.ANALYTICS_LABEL_MATCH,
        "plex_various_artists_split_events": words.ANALYTICS_LABEL_SPLIT,
        "plex_playlist_carry_events": words.ANALYTICS_LABEL_CARRY,
        "plex_playlist_repair_events": words.ANALYTICS_LABEL_REPAIR,
        "duplicate_user_data_events": words.ANALYTICS_LABEL_CARRY_USER,
        "rename_user_data_events": words.ANALYTICS_LABEL_RENAME,
    },
    "tracks_by_format": {
        "none": words.ANALYTICS_LABEL_NONE,
    },
    "bytes_by_format": {
        "none": words.ANALYTICS_LABEL_NONE,
    },
    "tracks_by_sample_rate": {
        "unknown": words.ANALYTICS_LABEL_UNKNOWN,
        "other": words.ANALYTICS_LABEL_OTHER,
    },
    "library_kpis": {
        "tracks": words.ANALYTICS_LABEL_TRACKS,
        "albums": words.ANALYTICS_LABEL_ALBUMS,
        "artists": words.ANALYTICS_LABEL_ARTISTS,
        "size": words.ANALYTICS_LABEL_SIZE,
        "playing_time": words.ANALYTICS_LABEL_PLAYING_TIME,
        "average_length": words.ANALYTICS_LABEL_AVERAGE_LENGTH,
    },
    "length_kpis": {
        "longest": words.ANALYTICS_LABEL_LONGEST,
        "shortest": words.ANALYTICS_LABEL_SHORTEST,
        "average": words.ANALYTICS_LABEL_AVERAGE,
        "median": words.ANALYTICS_LABEL_MEDIAN,
        "unknown": words.ANALYTICS_LABEL_UNTIMED,
    },
    "genre_kpis": {
        "genres": words.ANALYTICS_LABEL_GENRES,
        "tracks_without": words.ANALYTICS_LABEL_TRACKS_WITHOUT,
        "albums_without": words.ANALYTICS_LABEL_ALBUMS_WITHOUT,
    },
    "duplicate_kpis": {
        "groups": words.ANALYTICS_LABEL_GROUPS,
        "extra_copies": words.ANALYTICS_LABEL_COPIES,
        "reclaimable": words.ANALYTICS_LABEL_RECLAIMABLE,
    },
    "change_kpis": {
        "last_30_days": words.ANALYTICS_LABEL_CHANGES_RECENT,
        "undo_rate": words.ANALYTICS_LABEL_UNDONE,
        "recycled": words.ANALYTICS_LABEL_RECYCLED,
        "reclaimed": words.ANALYTICS_LABEL_RECLAIMED,
    },
}

_HEADINGS = {
    msg.text: msg
    for msg in (
        words.ANALYTICS_LABEL_ALBUMS,
        words.ANALYTICS_LABEL_ANSWERS,
        words.ANALYTICS_LABEL_APPROVED,
        words.ANALYTICS_LABEL_ARTISTS,
        words.ANALYTICS_LABEL_BYTES,
        words.ANALYTICS_LABEL_CANCELLED,
        words.ANALYTICS_LABEL_CHANGES,
        words.ANALYTICS_LABEL_COMPLETED,
        words.ANALYTICS_LABEL_COPIES_NUMBER,
        words.ANALYTICS_LABEL_COVERS,
        words.ANALYTICS_LABEL_DAY,
        words.ANALYTICS_LABEL_ENTRIES,
        words.ANALYTICS_LABEL_FAILED,
        words.ANALYTICS_LABEL_FILES,
        words.ANALYTICS_LABEL_FOUND,
        words.ANALYTICS_LABEL_GENRES,
        words.ANALYTICS_LABEL_IDENTIFIED,
        words.ANALYTICS_LABEL_ITEM,
        words.ANALYTICS_LABEL_LENGTH,
        words.ANALYTICS_LABEL_LOOKUPS,
        words.ANALYTICS_LABEL_MONTH,
        words.ANALYTICS_LABEL_NEEDS_ATTENTION,
        words.ANALYTICS_LABEL_NO_MATCH,
        words.ANALYTICS_LABEL_PERCENT,
        words.ANALYTICS_LABEL_REMOVALS,
        words.ANALYTICS_LABEL_RENAMES,
        words.ANALYTICS_LABEL_REPAIRS,
        words.ANALYTICS_LABEL_REQUESTS,
        words.ANALYTICS_LABEL_SECONDS,
        words.ANALYTICS_LABEL_SHARE,
        words.ANALYTICS_LABEL_SIZE,
        words.ANALYTICS_LABEL_SYNCS,
        words.ANALYTICS_LABEL_TAGS,
        words.ANALYTICS_LABEL_TRACKS,
        words.ANALYTICS_LABEL_WAITING_REVIEW,
        words.ANALYTICS_LABEL_WITH_COVER,
    )
}
_NOTES = {
    msg.text: msg
    for msg in (
        words.ANALYTICS_NOTE_SEE,
        words.ANALYTICS_NOTE_ALBUM,
        words.ANALYTICS_NOTE_TRACKS,
        words.ANALYTICS_NOTE_THEIR,
        words.ANALYTICS_NOTE_DUPLICATES,
        words.ANALYTICS_NOTE_ACTIVITY,
        words.ANALYTICS_NOTE_ALL,
        words.ANALYTICS_NOTE_TIMED,
        words.ANALYTICS_NOTE_LONGEST,
        words.ANALYTICS_NOTE_SHORTEST,
        words.ANALYTICS_NOTE_UNKNOWN,
        words.ANALYTICS_NOTE_REVIEW,
        words.ANALYTICS_NOTE_FAILURES,
        words.ANALYTICS_NOTE_UNRESOLVED,
        words.ANALYTICS_NOTE_FILE_TRANSACTIONS,
        words.ANALYTICS_NOTE_NAME_TRANSACTIONS,
        words.ANALYTICS_NOTE_COVER_TRANSACTIONS,
        words.ANALYTICS_NOTE_OPERATIONS,
        words.ANALYTICS_NOTE_WITHOUT,
        words.ANALYTICS_NOTE_NO_GENRE,
        words.ANALYTICS_NOTE_TABLE,
        words.ANALYTICS_NOTE_NO_GENRE_ALBUM,
        words.ANALYTICS_NOTE_ALBUM_GENRE,
        words.ANALYTICS_NOTE_CASE,
        words.ANALYTICS_NOTE_DECADES,
        words.ANALYTICS_NOTE_DECADE_ARTISTS,
        words.ANALYTICS_NOTE_DEBUT,
        words.ANALYTICS_NOTE_COMPLETE,
        words.ANALYTICS_NOTE_MISSING,
        words.ANALYTICS_NOTE_COVER_SIZES,
        words.ANALYTICS_NOTE_NO_EMBEDDED,
        words.ANALYTICS_NOTE_LARGEST_COPY,
        words.ANALYTICS_NOTE_DUPLICATE_FACTS,
        words.ANALYTICS_NOTE_ROOT,
        words.ANALYTICS_NOTE_FOLDERS,
        words.ANALYTICS_NOTE_SCANNED,
        words.ANALYTICS_NOTE_DAY,
        words.ANALYTICS_NOTE_MONTHS,
        words.ANALYTICS_NOTE_WEEKS,
        words.ANALYTICS_NOTE_MOVES,
        words.ANALYTICS_NOTE_REMOVED_SIZE,
        words.ANALYTICS_NOTE_REMOVED,
        words.ANALYTICS_NOTE_PLEX,
        words.ANALYTICS_NOTE_PLEX_REPAIRS,
        words.ANALYTICS_NOTE_PLEX_REPORT,
        words.ANALYTICS_NOTE_DECODE,
        words.ANALYTICS_NOTE_DECODE_STATUS,
        words.ANALYTICS_NOTE_MEASUREMENTS,
        words.ANALYTICS_NOTE_ORIGIN,
        words.ANALYTICS_NOTE_LOOKUPS,
        words.ANALYTICS_NOTE_OUTCOMES,
        words.ANALYTICS_NOTE_REQUESTS,
        words.ANALYTICS_NOTE_ERRORS,
        words.ANALYTICS_NOTE_CACHE,
        words.ANALYTICS_NOTE_EXPIRE,
        words.ANALYTICS_NOTE_FRESH,
        words.ANALYTICS_NOTE_HISTORY,
        words.ANALYTICS_NOTE_EMPTY_MONTHS,
        words.ANALYTICS_NOTE_EMPTY_WEEKS,
        words.ANALYTICS_NOTE_EMPTY_MOVES,
        words.ANALYTICS_NOTE_EMPTY_REMOVALS,
        words.ANALYTICS_NOTE_EMPTY_CHANGES,
        words.ANALYTICS_NOTE_EMPTY_PLEX,
        words.ANALYTICS_NOTE_EMPTY_REPAIRS,
        words.ANALYTICS_NOTE_EMPTY_DECODE,
        words.ANALYTICS_NOTE_EMPTY_LOOKUPS,
        words.ANALYTICS_NOTE_EMPTY_REQUESTS,
        words.ANALYTICS_NOTE_EMPTY_ERRORS,
        words.ANALYTICS_NOTE_EMPTY_CACHE,
        words.ANALYTICS_NOTE_EMPTY_FILTERS,
        words.ANALYTICS_NOTE_EMPTY_LIBRARY,
        words.ANALYTICS_CHART_EMPTY,
    )
}


def heading(text: str) -> str:
    """A series name or table heading, never a tag value."""

    return _known(text, _HEADINGS.get(text)) if viewing_draft() else text


def note(text: str) -> str:
    """Only built-in, complete notes and links have a display equivalent."""

    return _known(text, _NOTES.get(text)) if viewing_draft() else text


def _calendar_row(metric: str, row: MetricRow) -> MetricRow:
    key = row.key
    if metric.endswith("_by_month") and row.label == month_label(key):
        month = QDate.fromString(key + "-01", "yyyy-MM-dd")
        if month.isValid():
            return replace(row, label=display_locale().toString(month, "MMM yyyy"))
    if metric.endswith("_over_time") or metric == "changes_by_week":
        try:
            day = date.fromisoformat(key)
        except ValueError:
            return row
        original = day_label(key)
        if metric == "changes_by_week":
            if row.label == original.rsplit(" ", 1)[0]:
                return replace(
                    row,
                    label=display_locale().toString(QDate(day.year, day.month, day.day), "d MMM"),
                    detail=words.ANALYTICS_CHART_WEEK(date=display_date(day))
                    if row.detail == f"Week of {original}"
                    else row.detail,
                )
        elif row.label == original:
            return replace(row, label=display_date(day))
    return row


def _display_row(metric: str, row: MetricRow) -> MetricRow:
    key = row.key
    message = _ROWS.get(metric, {}).get(key)
    label = _known(row.label, message)
    if metric in {"tracks_by_genre", "albums_by_genre"} and not key:
        label = _known(row.label, words.LIBRARY_NO_GENRE)
    elif metric.endswith("_decade"):
        if key == "unknown":
            label = _known(row.label, words.ANALYTICS_LABEL_UNKNOWN_YEAR)
        elif key.isdigit() and row.label == f"{key}s":
            label = words.ANALYTICS_CHART_DECADE(year=key)
    elif (
        metric == "tracks_by_sample_rate"
        and key.isdigit()
        and len(key) <= 9
        and row.label == sample_rate_label(key)
    ):
        label = f"{display_number(int(key) / 1000)} kHz"
    elif metric == "storage_by_folder" and key.endswith("::direct"):
        folder = key.removesuffix("::direct")
        if row.label == f"Files directly in {folder}":
            label = words.ANALYTICS_CHART_DIRECT(folder=folder)
    elif metric.endswith(("_by_month", "_over_time")) or metric == "changes_by_week":
        return _calendar_row(metric, row)
    detail = note(row.detail)
    return replace(row, label=label, detail=detail)


def display_result(result: MetricResult) -> MetricResult:
    """Build display rows without modifying drill data or the result used for export."""

    if not viewing_draft() or result.metric not in _TITLES:
        return result
    return replace(
        result,
        title=metric_title(result.metric, result.title),
        subtitle=note(result.subtitle),
        note=note(result.note),
        drill_label=note(result.drill_label),
        rows=tuple(_display_row(result.metric, row) for row in result.rows),
        series=tuple(replace(item, label=heading(item.label)) for item in result.series),
    )
