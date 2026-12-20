"""Read-only measurement: Plex artist items against their tracks' tags (0.7.62).

Runs the ``plex.artists.audit`` engine (``application/plex_artist_audit``) over an inventory
database opened read-only (SQLite ``mode=ro`` and ``PRAGMA query_only``) and the configured Plex
server, reading Plex only (GET requests, one at a time: the artist catalog and the track
catalog; ``--cases`` adds a few exact reads). The Plex token comes from the saved credential
reference and is never printed. Nothing is written to the database, to Plex or next to a media
file; the report, the summary and the pilot go to ``--output-dir``.

Outputs:

* ``plex-artists.jsonl``: a header, one line per artist item (class, identities, plan) and a
  summary line;
* ``summary.json``: counts per class, repairable items and their steps, blockers, relations,
  the named cases (``--case-title`` titles and ``--case-path`` files) and timings;
* ``pilot.json``: a recommended pilot of at most ``--pilot-size`` repairable items (rating keys
  for ``plex.artists.repair.preview``), mixing the classes and remedies, smallest items first.
* ``summary.json`` also holds (0.7.68) ``merge_spelling_choices``: for each choice of
  ``plex_artist_merge_multi_match_spelling`` (``musicbrainz``, ``most_tracks``, ``review``) how
  many duplicate-artist groups it would merge (``mergeable_groups``, ``merged_by_rule``: the
  groups of two or more agent matches whose spelling it chose), with the review reasons; the
  groups of two or more agent matches without a decided spelling are ``multi_match_groups``.

Usage: ``uv run python scripts/measure_plex_artists.py --database <inventory.sqlite3>
--output-dir <dir> [--case-title "JA<U+0178>-Z"] [--case-path <file>] [--pilot-size 20]``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from beatneat.application.artist_names import (
    build_model,
    read_alias_graph,
    read_library_spellings,
    read_research_evidence,
)
from beatneat.application.intake_inbox import saved_intake_folders
from beatneat.application.plex_artist_audit import (
    ArtistCatalog,
    AuditResult,
    IdentityResolver,
    ItemAnalysis,
    audit_catalog,
    merge_settings,
    merge_spelling_choices,
    read_artist_catalog,
    read_inventory_index,
    repair_settings,
)
from beatneat.application.plex_integration import (
    PlexClient,
    PlexPathMapper,
    PlexTrackMembership,
)
from beatneat.config import UserSettings
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.domain.artist_names import PlexArtistItem, artist_spelling_key

_SETTINGS_KEY = "user-settings-v1"


def connect_read_only(database: Path) -> sqlite3.Connection:
    """The database opened read-only: ``mode=ro`` and ``PRAGMA query_only``."""

    connection = sqlite3.connect(
        f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=30, check_same_thread=False
    )
    connection.execute("PRAGMA query_only=ON")
    return connection


def read_only_session_factory(database: Path) -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite://", creator=lambda: connect_read_only(database), poolclass=NullPool
    )
    return sessionmaker(engine, expire_on_commit=False)


def saved_settings(database: Path) -> UserSettings:
    connection = connect_read_only(database)
    try:
        row = connection.execute(
            "SELECT value FROM app_settings WHERE key = ?", (_SETTINGS_KEY,)
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        return UserSettings()
    document = json.loads(row[0])
    known = {key: value for key, value in document.items() if key in UserSettings.model_fields}
    return UserSettings.model_validate(known)


def remedy(analysis: ItemAnalysis) -> str:
    """A short name of the planned repair ("retitle", "unmatch+retitle", "refile", ...)."""

    return analysis.plan.remedy


def save_catalog(path: Path, catalog: ArtistCatalog) -> None:
    """The Plex catalog as read, for a re-analysis without reading Plex again."""

    document = {
        "artists": [
            [item.rating_key, item.title, item.guid, item.album_count] for item in catalog.artists
        ],
        "tracks": [
            [track.rating_key, track.artist_rating_key, track.album_rating_key, track.file_paths]
            for tracks in catalog.membership.values()
            for track in tracks
        ],
        "track_count": catalog.track_count,
        "tracks_without_artist": catalog.tracks_without_artist,
    }
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")


def load_catalog(path: Path) -> ArtistCatalog:
    document = json.loads(path.read_text(encoding="utf-8"))
    membership: dict[str, list[PlexTrackMembership]] = {}
    for rating_key, artist, album, files in document["tracks"]:
        membership.setdefault(artist, []).append(
            PlexTrackMembership(rating_key, artist, album, tuple(files))
        )
    return ArtistCatalog(
        artists=tuple(
            PlexArtistItem(rating_key=key, title=title, guid=guid, album_count=count)
            for key, title, guid, count in document["artists"]
        ),
        membership=membership,
        track_count=int(document["track_count"]),
        tracks_without_artist=int(document["tracks_without_artist"]),
        read_seconds=0.0,
    )


def recommend_pilot(
    result: AuditResult, size: int, *, include: Sequence[str] = ()
) -> list[dict[str, Any]]:
    """At most ``size`` repairable items: the ``include`` items first (when repairable), then
    each remedy of each class in turn, smallest first (few tracks, so a wrong outcome is small
    and easy to check). A diacritics title is a judgement call ("JA<U+0178>-Z" is a styling,
    "Mario Pi<U+00F9>" a real name) and is only piloted when included by name."""

    chosen: list[ItemAnalysis] = []
    for key in include:
        analysis = result.analyses.get(key)
        if analysis is not None and analysis.plan.repairable and len(chosen) < size:
            chosen.append(analysis)
    buckets: dict[tuple[str, str], list[ItemAnalysis]] = {}
    for analysis in result.analyses.values():
        if not analysis.plan.repairable or analysis in chosen:
            continue
        if any(group.relation == "diacritics" for group in analysis.classification.groups):
            continue
        buckets.setdefault((analysis.item_class, remedy(analysis)), []).append(analysis)
    for items in buckets.values():
        items.sort(
            key=lambda item: (
                len(item.facts.tracks),
                item.facts.title.casefold(),
                item.facts.rating_key,
            )
        )
    order = sorted(buckets)
    while len(chosen) < size and any(buckets[key] for key in order):
        for key in order:
            if buckets[key] and len(chosen) < size:
                chosen.append(buckets[key].pop(0))
    return [
        {
            "rating_key": item.facts.rating_key,
            "title": item.facts.title,
            "class": item.item_class,
            "remedy": remedy(item),
            "track_count": len(item.facts.tracks),
            "agent_matched": item.facts.agent_guid is not None,
            "identities": [
                {
                    "canonical": group.identity.canonical,
                    "relation": group.relation,
                    "tracks": group.count,
                }
                for group in item.classification.groups
            ],
            "steps": [step.document() for step in item.plan.steps],
        }
        for item in chosen
    ]


def merge_document(result: AuditResult, key: str) -> dict[str, Any]:
    """One identity's merge plan with its items' titles, agent matches and track counts."""

    plan = result.merges[key]
    items = []
    for rating_key in plan.members:
        analysis = result.analyses.get(rating_key)
        if analysis is None:
            continue
        items.append(
            {
                "rating_key": rating_key,
                "title": analysis.facts.title,
                "class": analysis.item_class,
                "guid": analysis.facts.guid,
                "tracks": len(analysis.facts.tracks),
            }
        )
    return {**plan.document(), "items": items}


def named_cases(
    result: AuditResult,
    *,
    titles: Sequence[str],
    paths: Sequence[str],
) -> dict[str, Any]:
    """Every item whose title has the spelling key of a case title, and the item holding each
    case file."""

    keys = {artist_spelling_key(title): title for title in titles}
    by_title: dict[str, list[dict[str, Any]]] = {title: [] for title in titles}
    by_path: dict[str, list[dict[str, Any]]] = {path: [] for path in paths}
    wanted_paths = {path.casefold(): path for path in paths}
    for analysis in result.analyses.values():
        title_key = artist_spelling_key(analysis.facts.title)
        if title_key in keys:
            by_title[keys[title_key]].append(analysis.document())
        for track in analysis.facts.tracks:
            if track.path and track.path.casefold() in wanted_paths:
                by_path[wanted_paths[track.path.casefold()]].append(
                    {
                        "track_rating_key": track.rating_key,
                        "item": {
                            "rating_key": analysis.facts.rating_key,
                            "title": analysis.facts.title,
                            "class": analysis.item_class,
                            "guid": analysis.facts.guid,
                        },
                    }
                )
    return {"titles": by_title, "paths": by_path}


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--case-title", action="append", default=[])
    parser.add_argument("--case-path", action="append", default=[])
    parser.add_argument("--pilot-size", type=int, default=20)
    parser.add_argument(
        "--pilot-include",
        action="append",
        default=[],
        help="A rating key the pilot takes first when it is repairable (repeatable).",
    )
    parser.add_argument(
        "--catalog-cache",
        type=Path,
        help=(
            "A JSON file of the Plex catalog: read Plex and save it there when the file is "
            "missing, else analyse the saved catalog without reading Plex (development)."
        ),
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _arguments(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    output = arguments.output_dir
    output.mkdir(parents=True, exist_ok=True)
    database = arguments.database
    settings = saved_settings(database)
    if not (settings.plex_enabled and settings.plex_library_key and settings.plex_windows_root):
        print("Plex is not configured in this database's settings.", file=sys.stderr)
        return 2
    from beatneat.providers.credentials import SecureCredentialResolver

    token = SecureCredentialResolver().resolve(settings.plex_credential_ref or "")
    client = PlexClient(settings.plex_server_url, token=token, timeout_seconds=60)
    mapper = PlexPathMapper(settings.plex_windows_root, str(settings.plex_server_root))
    library_key = str(settings.plex_library_key)
    session_factory = read_only_session_factory(database)
    timings: dict[str, float] = {}

    def lap(name: str, started: float) -> None:
        timings[name] = round(time.monotonic() - started, 3)
        print(f"{name}: {timings[name]:.1f} s", flush=True)

    cache = arguments.catalog_cache
    cached = load_catalog(cache) if cache is not None and cache.is_file() else None
    started = time.monotonic()
    if cached is not None:
        plex_items = list(cached.artists)
    else:
        artists = client.list_artists(library_key)
        plex_items = [
            PlexArtistItem(
                rating_key=artist.rating_key,
                title=artist.title or "",
                guid=artist.guid,
                album_count=artist.album_count,
            )
            for artist in artists
            if artist.title
        ]
    lap("plex_artist_catalog_seconds", started)
    started = time.monotonic()
    # The saved Intake folders are held back from the counts, as in the app (0.8.59).
    library = read_library_spellings(
        session_factory, intake_folders=saved_intake_folders(session_factory)
    )
    research = read_research_evidence(session_factory, library.rows)
    aliases = read_alias_graph(session_factory)
    authority = {
        entry.spelling_key: entry for entry in ArtistNameAuthorityStore(session_factory).entries()
    }
    model = build_model(
        library=library,
        plex_items=plex_items,
        research=research,
        aliases=aliases,
        authority=authority,
        preference=settings.artist_name_canonical_source,
        featured_policy=settings.featured_artist_policy,
        join_style=settings.featured_artist_join_style,
    )
    lap("artist_name_model_seconds", started)
    started = time.monotonic()
    catalog = cached or read_artist_catalog(client, library_key, plex_items)
    if cache is not None and cached is None:
        save_catalog(cache, catalog)
    lap("plex_track_catalog_seconds", started)
    started = time.monotonic()
    inventory = read_inventory_index(session_factory)
    lap("inventory_seconds", started)
    started = time.monotonic()
    resolver = IdentityResolver(model, aliases)
    result = audit_catalog(
        catalog,
        inventory=inventory,
        resolver=resolver,
        mapper=mapper,
        settings=repair_settings(settings),
        merge=merge_settings(settings),
    )
    lap("audit_seconds", started)
    summary = {
        "read_only": True,
        "library_key": library_key,
        "plex": {
            "artists": len(plex_items),
            "agent_matched": sum(item.agent_guid is not None for item in plex_items),
            "tracks": catalog.track_count,
            "tracks_without_artist": catalog.tracks_without_artist,
        },
        "inventory_files": len(inventory.by_path),
        "identities": len(model.identities),
        "catalog_from_cache": cached is not None,
        "settings": repair_settings(settings).document(),
        "merge_settings": merge_settings(settings).document(),
        **result.summary(),
        "merge_spelling_choices": merge_spelling_choices(
            result, resolver=resolver, settings=merge_settings(settings)
        ),
        "cases": named_cases(result, titles=arguments.case_title, paths=arguments.case_path),
        "timings": timings,
    }
    report = output / "plex-artists.jsonl"
    with report.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps({"kind": "header", **summary["plex"]}, ensure_ascii=False) + "\n")
        for analysis in result.ordered():
            stream.write(
                json.dumps({"kind": "item", **analysis.document()}, ensure_ascii=False) + "\n"
            )
        stream.write(json.dumps({"kind": "summary", **summary}, ensure_ascii=False) + "\n")
    pilot = recommend_pilot(
        result, max(0, min(arguments.pilot_size, 256)), include=arguments.pilot_include
    )
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output / "pilot.json").write_text(
        json.dumps(
            {
                "rating_keys": [item["rating_key"] for item in pilot],
                "items": pilot,
                "operation": "plex.artists.repair.preview",
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (output / "merges.jsonl").write_text(
        "".join(
            json.dumps(merge_document(result, key), ensure_ascii=False) + "\n"
            for key in sorted(result.merges)
        ),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                key: summary[key]
                for key in ("class_counts", "repairable_counts", "merge", "merge_spelling_choices")
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
