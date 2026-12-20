"""Library Catalogue Source: release dates from the German National Library's catalogue.

A source of album batches: for each album it asks the catalogue (the SRU interface on the host
the user granted, ``services.dnb.de``) for records of the album's title and artist, and keeps
those whose title, creator and track count are the album's. Then:

* exactly one record matches: each track gets evidence that supports (or conflicts with) its
  date and label, and a track **without a date** gets a proposal of the record's year;
* none or several match: nothing is said;
* the catalogue cannot be asked or read (the permission is not granted, the request failed or
  was refused, a slow or oversized answer, a redirect, malformed XML): no evidence, never a
  conflict. A "too many requests" answer stops the lookups for the rest of the run.

Answers are remembered in the plugin's store between runs (option ``remember``), at most
:data:`MAX_REMEMBERED` albums, so a second run asks the catalogue nothing it already asked.
"""

from __future__ import annotations

import hashlib

from beatneat_plugin import Batch, Host, Plugin, Results, Track

from library_catalogue_source.catalogue import (
    CatalogueAnswerError,
    Record,
    matching,
    normalized,
    query_url,
    record_url,
    records,
    same_name,
)

PLUGIN = Plugin()
CONTRIBUTION = "catalogue"
MAX_REMEMBERED = 300
_INDEX_KEY = "catalogue:remembered"


def catalogue_host() -> str | None:
    """The host the user granted (the manifest declares one); ``None`` when none is granted."""

    hosts = PLUGIN.grants.get("network") or []
    return str(hosts[0]) if hosts else None


def _album_of(batch: Batch) -> tuple[str, str, int]:
    first = batch.tracks[0]
    album = first.text("album")
    artist = first.text("album_artist") or first.text("artist")
    if batch.album and batch.album.get("parts") == 1:
        count = int(batch.album.get("tracks", len(batch.tracks)))
    else:
        totals = {track.get("track_total") for track in batch.tracks} - {None}
        count = int(totals.pop()) if len(totals) == 1 else len(batch.tracks)
    return album, artist, count


def _cache_key(album: str, artist: str) -> str:
    digest = hashlib.sha256(f"{normalized(artist)}\n{normalized(album)}".encode()).hexdigest()
    return f"catalogue:{digest[:32]}"


def _remember(host: Host, key: str, found: list[Record]) -> None:
    index = host.get(_INDEX_KEY) or []
    if key in index:
        index.remove(key)
    index.append(key)
    while len(index) > MAX_REMEMBERED:
        host.set(index.pop(0), None)
    if host.set(key, [record.document() for record in found]):
        host.set(_INDEX_KEY, index)


def look_up(host: Host, run: str, album: str, artist: str, remember: bool) -> list[Record] | None:
    """The catalogue's records for the album, or ``None`` (no evidence) when it could not be
    asked or read."""

    address = catalogue_host()
    if address is None:
        host.log("The catalogue's network permission is not granted, so nothing is looked up.")
        return None
    if host.get(f"catalogue:paused:{run}"):
        return None
    key = _cache_key(album, artist)
    if remember:
        cached = host.get(key)
        if isinstance(cached, list):
            return [Record.from_document(item) for item in cached if isinstance(item, list)]
    answer = host.fetch(query_url(address, album, artist))
    if answer is None:
        host.log(f"No evidence: the catalogue could not be asked ({host.last_refusal}).")
        return None
    if answer.status == 429:
        host.set(f"catalogue:paused:{run}", True)
        host.log("The catalogue asked for fewer requests; the rest of this run asks no more.")
        return None
    if answer.status != 200 or "xml" not in answer.content_type:
        host.log(f"No evidence: the catalogue answered {answer.status}.")
        return None
    try:
        found = records(answer.body)
    except CatalogueAnswerError as exc:
        host.log(f"No evidence: {exc}")
        return None
    if remember:
        _remember(host, key, found)
    return found


def _evidence(results: Results, track: Track, record: Record, address: str, count: int) -> None:
    link = record_url(address, record.id)
    results.add_evidence(
        track,
        "album",
        True,
        f"The library holds one record of this album by this artist with {count} tracks.",
        weight=0.5,
        url=link,
    )
    date = track.text("date")
    if date and record.year is not None:
        agrees = date[:4] == str(record.year)
        results.add_evidence(
            track,
            "date",
            agrees,
            f"The library's record gives the year {record.year}.",
            weight=0.6 if agrees else 0.4,
            url=link,
        )
    label = track.text("publisher")
    if label and record.label:
        agrees = same_name(label, record.label)
        results.add_evidence(
            track,
            "publisher",
            agrees,
            f"The library's record names the label {record.label}.",
            weight=0.4,
            url=link,
        )


@PLUGIN.source(CONTRIBUTION)
def catalogue(batch: Batch, results: Results, host: Host) -> None:
    if not batch.tracks:
        return
    album, artist, count = _album_of(batch)
    if not album or not artist:
        return
    found = look_up(host, batch.run, album, artist, bool(batch.options.get("remember", True)))
    if not found:
        return
    exact = [record for record in matching(found, album, artist) if record.tracks == count]
    if len(exact) != 1:
        return
    record = exact[0]
    address = catalogue_host() or ""
    for track in batch.tracks:
        _evidence(results, track, record, address, count)
        if not track.text("date") and record.year is not None:
            results.propose(
                track,
                {"date": str(record.year)},
                "The German National Library's catalogue holds exactly one record of this "
                f"album by this artist with {count} tracks, published in {record.year}.",
                evidence=[
                    {
                        "supports": True,
                        "weight": 0.6,
                        "summary": f"The library's record gives the year {record.year}.",
                        "url": record_url(address, record.id),
                    }
                ],
            )
    host.progress(batch.index, batch.count)


__all__ = ["CONTRIBUTION", "PLUGIN", "catalogue", "catalogue_host", "look_up"]
